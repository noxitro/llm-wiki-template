"""機械の点検。AI を使わずに、決まり(rules/schema.md)どおりかを確かめる。"""
from __future__ import annotations

import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable, Collection, Iterable, Iterator, NamedTuple

from . import pages
from .common import (ACTOR_RE, BUNDLE, CLOCK_SKEW, COMMON, CONFIDENCES, EVIDENCE_KINDS, EVIDENCE_TYPE, HIDDEN_RE, INDEX, MAX_LINE, MAX_PAGE_BYTES, NOT_READ, POLICY_DIR, RAW, SLUG_RE, STATUSES, WIKI_CONFIG, WINDOWS_RESERVED,
                     X, X_CLOSED, X_CONFIDENCE, X_CREATED, X_EVIDENCE, X_FORMAT, X_FROM, X_KEYWORDS, X_KIND, X_PURGED, X_QUESTION, X_RECHECK_WHEN, X_UNUSED, X_USER, X_VALID_DAYS, is_evidence, name_problem,
                     one_line, parse_time, path_of_resource, scope_of, short, some_of, visible)
from .frontmatter import Doc, YamlError, dicts_of, list_of, split, strings_of, text_of

ERROR, WARN = "ERROR", "WARN"
TITLE_MAX, DESCRIPTION_MAX, KEYWORD_MAX, RECHECK_MAX, DEPTH_MAX = 120, 400, 80, 200, 4
# 直した理由・「使わない」にした理由と、人への質問の長さ
WHY_MAX, QUESTION_MAX = 200, 300
# 広すぎるタグ: ページ(下書きと確定)がこの数以上の wiki で、この割合を超えるページに付いているもの
BROAD_FROM, BROAD_SHARE = 100, 0.15
AS_CODE = "コードや記号のことなら、バッククォート(`)で囲む"
IN_FUTURE = "未来の日時"
BAD_STATUS = f"status は {' / '.join(STATUSES)} のどれか"
BAD_LIMIT = "stale_after を日時として読めない"
BAD_SOURCE = "sources の resource は `/raw/<年>/<月>/<日>/<名前>.md` の形で書く"
BAD_REFERENCE = "[表示][名前] の形のリンクがある"
NO_TAGS = "タグが無い(1 個以上付ける。置くフォルダと同じ名前は、数に入らない)"


class Finding(NamedTuple):
    level: str
    where: str
    message: str


def _re(pattern: str) -> re.Pattern:
    r"""日本語は字の間を空けずに書くので、\b と \w は英数字だけで見る(`鍵はAKIA…を使う` のように、すぐ隣に日本語が来る)。"""
    return re.compile(pattern, re.ASCII)


# 日本語の入力で混ざる空白と記号。長さを変えずに置き換えてから探す
_WIDE = str.maketrans({"\u3000": " ", "\u00a0": " ", "：": ":", "＝": "="})
# 表のセルの中の改行。これも、長さを変えずに空白にする
_BREAK = _re(r"(?i)<br\s{0,2}/?>")
_NAME = r"[^\\/\s<>\"'`*%$({\[|:;,]+"
# 人の名前でない、決まった利用者(OS・CI・公式の置き場所)
_NOT_PERSON = (r"(?!(?i:public|default|all users|runner|runneradmin|user|username|shared|vagrant|ubuntu|root|app|node|linuxbrew|site|vsts|vscode|circleci|jovyan"
               r"|containeradministrator|vssadministrator|jenkins|gradle|gitlab-runner|ec2-user|azureuser|codespace)(?![\w.-]))")
# `/home/にある` のように、名前でなく文の続き
_NOT_TEXT = r"(?![ぁ-ん、。・」)]|以下|配下|直下|ディレクトリ|フォルダ|領域|パーティション)"
# ひらがなだけの名前(後ろに区切りが続くときだけ)。`C:\Users\または/home/` のような、つなぎの言葉は除く
_HIRAGANA_NAME = (r"(?!(?:または|もしくは|あるいは|および|から|まで|より|など|ごと|とか|なら|では|には|とは|(?:だけ)?で(?:は)?なく|のように|のような|のかわりに|にある|にあたる)[\\/])"
                  r"(?=[ぁ-んー]{2,12}[\d_-]{0,6}[\\/])")
_SEP = r"(?:[\\/]|%5[Cc]|%2[Ff]){1,4}"
# パスを、空けずに続けて書くオプションの後ろ(`-I/home/…`・`-S/home/…`・`-isystem/home/…`)。`team-B/home/…` は、名前の続き
_OPTION = r"(?<=-[A-Za-z])(?<!\w-[A-Za-z])|(?<=-isystem)|(?<=-iquote)|(?<=-idirafter)|(?<=-iframework)|(?<=-imsvc)"
# 後ろが \ なら、手前に何が付いていてもドライブ(`/IC:\…`・`-external:IC:\…`・`-FoC:\…`)
_DRIVE = r"(?:(?:\b|(?<=%2[Ff])|" + _OPTION + r")[A-Za-z](?::|%3[Aa])|[A-Za-z]:(?=\\))"
# @ の後ろにあっても、メールアドレスでないもの(ファイルの拡張子と systemd の単位)
_NOT_DOMAIN = ("png|jpe?g|gif|svg|webp|ico|m?js|cjs|tsx?|jsx|json|s?css|html?|xml|ya?ml|toml|txt|log|java|kt|cs|cpp|hpp|bat|ps1|exe|dll|lib|service|timer|socket|target|mount|slice|scope"
               "|tar|t?gz|xz|bz2|zst|whl|jar|nupkg|rb|targets|props|dylib|pdb|obj")
PERSONAL_PATTERNS = [
    # C:\Users\…(\ が重なった形も)、Git Bash の /c/Users/…、WSL の /mnt/c/Users/…、Cygwin と Docker の置き場所
    ("ローカルのユーザーフォルダ", _re("(?:" + _DRIVE + _SEP + r"|(?:(?<![\w.~-])|" + _OPTION + r")(?:/mnt(?:/host)?|/cygdrive|/host_mnt|/run/desktop/mnt/host)?/[A-Za-z]/)(?i:users)" + _SEP + _NOT_PERSON
                                + "(?:" + _NOT_TEXT + "|" + _HIRAGANA_NAME + ")" + _NAME)),
    # Mac と Linux。小文字の /users/ は API のパスに多いので見ない
    ("ローカルのユーザーフォルダ", _re(r"(?:(?<![\w.~-])|" + _OPTION + r")(?<!GET )(?<!PUT )(?<!HEAD )(?<!POST )(?<!PATCH )(?<!DELETE )(?:/|%2[Ff])(?:Users|home)(?:/|%2[Ff])" + _NOT_PERSON + _NOT_TEXT + _NAME)),
    # Windows から見た WSL の中
    ("ローカルのユーザーフォルダ", _re(r"(?i)[\\/]{2,4}wsl(?:\.localhost|\$)" + _SEP + r"[^\\/\s]{1,64}" + _SEP + "home" + _SEP + _NOT_PERSON + _NOT_TEXT + _NAME)),
    # フォルダの名前に畳んだ形(C--Users-taro-…)
    ("ローカルのユーザーフォルダ", _re(r"(?i)\b[a-z]--users-(?!public\b|default\b)[a-z0-9]+")),
    ("メールアドレス", _re(r"(?<![\w.+/@$-])(?!(?:git|no-?reply|this|super|return)@)[\w.+-]{1,64}@(?!v?\d[\d.-]*\.\d)(?!example\.(?:com|org|net)\b)(?![\w.-]{0,80}noreply)[\w-]{1,63}(?:\.[\w-]{1,63}){0,6}"
                                r"\.(?!(?i:" + _NOT_DOMAIN + r")\b)[A-Za-z]{2,24}\b")),
]

# 名前と値の区切り。空白でそろえた表・設定ファイル・JSON(文字列の中に入れた形も)。`=>` は、後ろが引用符のときだけ(式の => と分ける)
_SET = r"\\?[\"']?\s{0,4}[ \t]{0,36}(?::=|=>(?=[ \t]{0,4}[\"'])|[:=](?!>))\s{0,4}(?:\\(?=[\"']))?"
# 設定や変数を指しているだけの書き方は、値ではない
_NOT_REFERENCE = r"(?!(?:settings|config|cfg|conf|options|opts|args|self|this|os|process|env|environment|app|context|ctx|secrets|vars?|request|req|props|builder|credentials)\.)"
# パスワードの置き場所を指す URL(op://… など)と、Terraform の参照
_NOT_POINTER = r"(?![\"']?[a-z][a-z0-9+.-]{1,20}://)(?!(?:module|data|local|each|path)\.|(?-i:[a-z][a-z0-9]*(?:_[a-z0-9]+)+\.[a-z]\w*\.[a-z_]+))"
# 「パスワード: 1Passwordで管理する」のように、しまい方や計算の方法の名前
# (`bitwarden2024` のようなパスワードと取り違えないように、計算の方法は決まった形だけ、製品の名前は後ろに日本語が続くときだけ)
_NOT_METHOD = (r"(?!(?:1password(?:\.com)?|keepass2|argon2(?:id|i|d)?(?:[-_]v[\d.]+)?|pbkdf2(?:[-_]?hmac)?(?:[-_]?sha-?\d{1,3})?|aes-?\d{3}(?:-?[a-z]{3})?|sha\d{3}[-_]?crypt"
               r"|(?:hmac-)?sha-?\d{1,3}(?:[-/]\d{3})?|utf-?\d{1,2}(?:le|be)?)(?:[^!-~]|$)|(?:1password|bitwarden|keepass|keyvault|bcrypt|scrypt)[\w./-]*[^\x00-\x7f])")
# `shadow_pass: 0.8132ms` のような、描画・コンパイル・テストの工程の名前と、その値
_STAGE = (r"(?:\d+|z|ui|taa|raster|fragment|vertex|skybox|optimizer|optimize|llvm|num|tests|unit|first|second|third|last|next|final|main|render|shadow|depth|color|light(?:ing)?|geometry"
          r"|gbuffer|post|pre|base|forward|deferred|compute|blur|bloom|ssao|opaque|transparent|sub|multi|single|one|two)")
_NOT_RESULT = (r"(?!\s|(?-i:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?![!-~])|\d+/\d+|\d{1,6}(?:\.\d{1,6})?(?:[mun]?s|fps|[kmg]b|x|%)(?![!-~])|\d{4}-\d\d-\d\d(?:T|(?![!-~])))")
# 決まったフォルダの下を指すパスも、値ではない(base64 の鍵は `/` で始まることがあるので、`/` だけでは除かない)
_NOT_PATH = r"(?!~/|\.{1,2}/|/(?:etc|usr|var|opt|run|app|root|mnt|srv|home|secrets?|certs?|keys?)/)"
_MIXED = r"(?=[!#-&(-~]{0,200}[0-9])(?=[!#-&(-~]{0,200}[A-Za-z])"
# 変数や式でない値
_LITERAL = r"(?![$%{<(])(?![^\s\"';]{0,200}(?:[(<]|\$[{(]|\{\{))" + _MIXED
_CHARS = r"[A-Za-z0-9+/=_.~!@#%^&-]"
# 後ろに ( や [ が続くのは、関数や配列(`<int>(` は関数、`<sub>(` は飾り)
_VALUE = r"(?P<v>" + _CHARS + r"{12,})(?!" + _CHARS + r"|[(\[]|<(?!(?:su[bp]|small)>)[\w:,*& ]{1,60}>[({])"
# 同じコマンドの引数の間(行の終わりの \ や ` で、次の行に続くことがある)
_NEXT = r"(?<=\\)\n|(?<=\s`)\n"
_ARGS = r"(?:[^\n]|" + _NEXT + r"){0,400}?\s"
# && や ; の後ろの、別のコマンドまでは見ない
_ONE = r"(?:[^\n;&|]|" + _NEXT + r"){0,400}?\s"
# 見本に書く値
_SAMPLE = r"(?![A-Z]{2,20}(?:_[A-Z]{2,20}){1,5}\b|(?i:your|my)[_-])"

_KEY = _re(r"(?i)(?<![A-Za-z])(?:[A-Za-z0-9]{1,30}[_-]){0,4}(?:secret|token|api[_-]?key|access[_-]?key|account[_-]?key|private[_-]?key)"
           r"(?:[_-](?:id|key))?" + _SET + _NOT_REFERENCE + r"[\"']?" + _NOT_PATH + _MIXED + _VALUE)
# accessToken や clientSecret のように、つなげて書いた名前
_JOINED_KEY = _re(r"(?i)(?:(?:access|refresh|auth|bearer|(?<![a-z])id|session|api|client|app|shared|account|private|secret|webhook|jwt|signing|encryption|bot|openai|master|subscription)[_-]?"
                  r"(?:token|secret|key|accesskey))" + _SET + _NOT_REFERENCE + r"[\"']?" + _NOT_PATH + _LITERAL + _VALUE)
# `tokenizer_state_v2` や `oauth2Client.credentials.access_token` のような、変数の名前と、その後ろ
_WORD = r"[a-z]+\d{0,3}(?:_[a-z]+\d{0,3}|[A-Z][a-z]+\d{0,3})*"
_VARIABLE = _re(_WORD + r"(?:(?:\.|->|::)" + _WORD + r"){0,5}(?:(?P<end>[;,)])(?![\w+/=-])|(?=\s|$))")
_DECLARED = _re(r"(?:\b(?:const|let|var|val)\s|\b(?:self|this)\.|->)[^\s=]{1,80} = $|[a-z][^\s=]{0,80} := $")

# Cookie の値を、囲んだ引用符が閉じる所まで(後ろに続く別の引数や見出しは見ない)
# (`**Cookie**:`・`"Cookie" : "…"`・`"HTTP_COOKIE"=>"…"` と、文字列の中の `\r\nCookie:` も)
_COOKIE_NAME = r"(?:(?<![\w-])|(?<=\\n))(?:set-|http_)?cookie(?:[\\\"'*`]{0,3}[ \t]{0,20}:|[\"'\]][ \t]{0,20}=>)"
_COOKIE = _re(r"(?i)" + _COOKIE_NAME + r"(?:\[\]string|[\s\[\\\"'*{(bfru]){0,60}"  # 値の始まりは、次の行や、`b'`・`f"`・`[]string{"` の後ろのことがある
              r"(?:(?<==)[\\^]{0,3}[\"'{\[][^\n;]{0,400}[\"'}\]](?=;)|(?<=[\w\\'])'(?=[\w\\'])"  # 値の中の引用符(`g_state={"i_l":0};`・`a='$A';`・`it's`)では終えない
              r"|(?!" + _COOKIE_NAME + r"|\\n[\w-]{1,64}:)[^\n\"']|(?<==)\"[^\n\"]*\"|[\"'],\s{0,60}[bfru]{0,2}\\?[\"'](?=[^\s=;:/?\"']{1,64}=))*")  # 配列なら、次の要素も見る
# その中の 1 組(Domain と Path は、伏せなくてよい)。手前が空白だけなら、Go の表示(`[a=b; Path=/ sid=…; Path=/]`)か、名前で分かるものだけを見る(`trace_id=…` などと分ける)
_PAIR = _re(r"(?i)(?:[;:,*\"'\[|`]\s{0,60}|\s(?=[^\s;\"']{21,}[;\]]|[^\s=;:/?\"']{0,40}(?:sess|(?<![a-z])sid(?![a-z])|auth|token|csrf|jwt)[^\s=;:/?\"']{0,40}=))"
            r"(?!(?:domain|path)=)[^\s=;:/?\"']{1,64}=\"?" + _LITERAL + r"(?P<v>[^\s;\"']{20,})")

# v は値。見つけたときに見せるのは、その手前まで
SECRET_PATTERNS = [
    ("AWS のアクセスキー", _re(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub のトークン", _re(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("GitLab のトークン", _re(r"\bgl(?:pat|rt|dt|ptt|cbt|ft|soat)-[A-Za-z0-9_\-]{20,}")),
    ("API キー", _re(r"\b(?:sk|pk|rk)[-_](?=[A-Za-z0-9_-]{0,60}?(?=[A-Za-z]{0,40}[0-9])[A-Za-z0-9]{16})[A-Za-z0-9_\-]{20,}")),
    ("Slack のトークン", _re(r"\b(?:xox[abeprs]-[A-Za-z0-9\-]{10,}|xapp-\d-[A-Za-z0-9\-]{20,})")),
    ("Webhook の URL", _re(r"https://hooks\.slack\.com/services/(?P<v>T[A-Za-z0-9]+/B[A-Za-z0-9]+/[A-Za-z0-9]{8,})")),
    ("Webhook の URL", _re(r"https://(?:\w+\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/(?P<v>[\w-]{10,})")),
    ("Google の API キー", _re(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("Hugging Face のトークン", _re(r"\bhf_[A-Za-z0-9]{30,}")),
    ("npm のトークン", _re(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("JWT", _re(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("URL の中のパスワード", _re(r"\b[a-z][a-z0-9+.-]{1,20}://[^\s/:@]{0,64}:(?!\$|\{|%\w{1,40}%@|[^\s/@]{0,128}\$[{(])"
                               r"(?!(?:[*xX]+|(?i:password|passwd|pass|pw|postgres|guest|example|secret|token))@)(?P<v>[!#$%&()*+,.0-9:;=?A-Z^_a-z|~-]{3,128})@(?!sha256:)")),
    ("秘密鍵", _re(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY(?: BLOCK)?-----"
                        r"(?=(?:(?!-----(?:BEGIN|END))[^<`]){0,300}?[A-Za-z0-9+/=]{40})")),  # 見出しだけなら、鍵の形の説明か、伏せた後
    ("Authorization の値", _re(r"(?i:\bauthorization[\"']?\s{0,4}[:=]\s{0,4}[\"']?(?:bearer|basic|token|apikey)\s{1,4})" + _SAMPLE + r"(?P<v>[A-Za-z0-9._~+/=-]{12,})")),
    ("PyPI のトークン", _re(r"\bpypi-[A-Za-z0-9_-]{40,}")),
    ("Google OAuth の鍵", _re(r"\bGOCSPX-[A-Za-z0-9_-]{20,}")),
    ("DigitalOcean のトークン", _re(r"\bdo[opr]_v1_[0-9a-f]{40,}")),
    ("SendGrid の API キー", _re(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}")),
    ("Vault のトークン", _re(r"\bhv[sb]\.[A-Za-z0-9_-]{20,}")),
    ("Docker Hub のトークン", _re(r"\bdckr_pat_[A-Za-z0-9_-]{20,}")),
    # auth はよくある項目の名前なので、`名前:パスワード` を base64 にした形(先頭の 9 字が ASCII。Docker など)と、16 進の長い値だけを見る
    ("認証情報", _re(r"\"auth\"\s{0,4}:\s{0,4}\"(?P<v>(?:[I-Za-f][C-HS-Xi-ny-z0-3][A-Za-z0-9+/]{2}){3}[A-Za-z0-9+/]{4,}={0,2}|(?=[a-f]*[0-9])(?=[0-9]*[a-f])[0-9a-f]{32,128})\"")),
    ("Google のアクセストークン", _re(r"\bya29\.[A-Za-z0-9_-]{20,}")),
    ("Stripe の署名の鍵", _re(r"\bwhsec_[A-Za-z0-9]{20,}")),
    ("NuGet の API キー", _re(r"\boy2[a-z0-9]{43}\b")),
    ("署名付き URL の署名", _re(r"[?&]sig=(?P<v>[A-Za-z0-9%+/=_-]{20,})")),
    ("コマンドに書いたパスワード", _re(r"\bcurl\b" + _ARGS + r"(?:-u|--user)[ =]?[\"']?[^\s:\"'$<]{1,64}:" + _LITERAL + r"(?P<v>[^\s\"']{6,})")),
    ("コマンドに書いたパスワード", _re(r"\b(?:docker|podman|nerdctl|helm\s{1,4}registry)\s{1,4}login\b" + _ONE + r"-p[ =]?[\"']?" + _LITERAL + r"(?P<v>[^\s\"']{8,})")),
    ("コマンドに書いたパスワード", _re(r"\b(?:mysql|mariadb)[a-z-]{0,10}\b(?:[^\n]|" + _NEXT + r"){0,400}?(?:\s[\"']?|,[\"'])-p(?!ort\b|[A-Za-z.-]*[=:]|[\d.:]+:\d)[\"']?" + _LITERAL + r"(?P<v>[^\s\"']{8,})")),
    ("コマンドに書いたパスワード", _re(r"(?i)(?:\bsshpass\s{1,4}-p\s{0,4}|(?<![\w-])-(?:store|key)pass\s{1,4}|\bConvertTo-SecureString\s{1,4}(?:-(?:String|AsPlainText|Force)\s{1,4}){0,3})[\"']?(?!-)" + _LITERAL + r"(?P<v>[^\s\"']{8,})")),
    ("コマンドに書いたパスワード", _re(r"(?i)(?<![\w-])--?pass(?:word|wd)?\s{1,4}[\"']?(?!-)" + _LITERAL + r"(?P<v>[!#-&(-~]{8,})")),
    ("コマンドに書いた鍵", _re(r"(?i)(?<![\w-])--(?:token|api-?key)[ =]{1,4}[\"']?(?!-)" + _LITERAL + r"(?P<v>[!#-&(-~]{12,})")),
    # Gradle の `storePassword "…"` と、SQL の `PASSWORD '…'`(`grep password 'a.yml'` のファイルの名前は除く)
    ("パスワードや鍵の値", _re(r"(?i)password[ \t]{1,4}(?P<q>[\"'])" + _NOT_POINTER + _NOT_PATH + r"(?![\w./-]{1,100}\.[a-z]{2,4}[\"'])" + _LITERAL + r"(?P<v>[!#-&(-~]{8,})(?P=q)")),
    ("Cookie の値", _COOKIE),
    ("パスワードや鍵の値", _KEY),
    ("パスワードや鍵の値", _JOINED_KEY),
    # パスワードは短い。pwd は作業フォルダの意味でも使うので、パスなら見ない
    ("パスワードや鍵の値", _re(r"(?i)(?:password|passwd|(?<![a-z])pwd(?=" + _SET + r"[\"']?(?![/~\\\s\"']|[a-z]:[\\/])))" + _SET + _NOT_REFERENCE + _NOT_POINTER + _NOT_METHOD + r"[\"']?" + _NOT_PATH + _LITERAL
                               + r"(?P<v>[!#-&(-+\-.-~]{8,})")),
    # pass は、テストの結果や描画の工程(shadow_pass)にも使う。大文字の環境変数でなければ、工程の名前と、結果の形の値を除く
    ("パスワードや鍵の値", _re(r"(?i)(?:(?<![A-Za-z0-9])(?:(?-i:(?:[A-Z0-9]{1,30}_){1,4}PASS)|(?:[A-Za-z0-9]{1,30}[_-]){0,3}(?!" + _STAGE + r"[_-])[A-Za-z0-9]{1,30}[_-]pass)"
                               r"(?=" + _SET + r"[\"']?" + _NOT_RESULT + ")"
                               r"|passphrase|パスワード|client-key-data|:_auth|secret_key_base)" + _SET + _NOT_REFERENCE + _NOT_POINTER + _NOT_METHOD
                               + r"[\"']?" + _NOT_PATH + _LITERAL + r"(?P<v>[!#-&(-+\-.-~]{8,})")),
    # XML の要素と、名前と値を別の属性に書く形
    ("パスワードや鍵の値", _re(r"(?i)<(?:\w{0,30}(?:password|passwd|secret|token|apikey))>\s{0,4}(?![$%{])" + _MIXED + r"(?P<v>[^\s<>]{8,})</")),
    ("パスワードや鍵の値", _re(r"(?i)\b(?:key|name)=\"[^\"\n]{0,60}(?:password|passwd|secret|token|apikey)\"\s{1,4}value=\"(?![$%{])" + _MIXED + r"(?P<v>[^\s\"]{8,})\"")),
]


def local_names() -> list[str]:
    """この PC のユーザー名とホームのフォルダ。その場で調べ、どこにも書かない。"""
    names = {Path.home().name, os.environ.get("USERNAME", ""), os.environ.get("USER", "")}
    # 短い名前や、ふつうの語と重なる名前は、関係の無い所に当たる
    return [n for n in names if len(n) >= 4 and _re(_NOT_PERSON + ".").match(n) and n.lower() not in ("admin", "administrator", "build", "test")]


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _puts_variable(text: str, m: re.Match) -> bool:
    """`self.token = tokenizer_state_v2` のように、コードで別の変数を入れているだけか。

    `名 = 値` だけの行は、設定ファイルと見分けが付かないので、値として見る。
    """
    at = m.start("v")
    name = _VARIABLE.match(text, at) if text[at - 3:at] in (" = ", ":= ") else None
    return bool(name and (name["end"] or _DECLARED.search(text, max(at - 100, 0), at)))


def _matches(pattern: re.Pattern, text: str) -> Iterator[re.Match]:
    for m in pattern.finditer(text):
        if pattern is _COOKIE:  # 1 行に何組も並ぶ
            yield from _PAIR.finditer(text, *m.span())
        elif pattern not in (_KEY, _JOINED_KEY) or not _puts_variable(text, m):
            yield m


def check_text(where: str, text: str, hint: bool = False) -> list[Finding]:
    """鍵と個人の情報らしいもの。見つけた値は出さず、行番号だけを知らせる。

    hint なら、どこのことかが分かるように、値の手前の文字(`token = …`)を見せる。手前にも別の値があることがあるので、渡した本人への返事だけに使う。
    """
    plain = _BREAK.sub(lambda m: " " * len(m.group()), text.translate(_WIDE))
    found: dict[tuple[str, str], dict[int, str]] = {}
    for patterns, fix in ((SECRET_PATTERNS, "値を `<伏せ字>` に置き換える"), (PERSONAL_PATTERNS, "`~` や `<ユーザー>` に置き換える")):
        for name, pattern in patterns:
            for m in _matches(pattern, plain):
                at = m.start("v") if "v" in m.re.groupindex else m.start()
                found.setdefault((name, fix), {}).setdefault(at, one_line(text[max(m.start(), at - 60):at] or m.group(0)[:3]))
    out = []
    for (name, fix), places in found.items():
        shown = sorted(places)[:20]
        spots = "、".join(f"`{places[at]}…`" if hint else f"{_line(text, at)} 行目" for at in shown) + (" ほか" if len(places) > len(shown) else "")
        out.append(Finding(ERROR, where, f"{name}らしいものがある({f'{len(places)} か所: ' if len(places) > 1 else ''}{spots})。{fix}"))
    return out


def check_hidden(where: str, doc: Doc, level: str = ERROR, hint: bool = False) -> list[Finding]:
    """画面を書き換える文字と、目に見えない文字。YAML では `\\u001b` とも書けるので、読んだ後の値で見る。hint は check_text と同じ。"""
    found = [(key, char) for key, value in doc.fields.items() for text in _texts(value) for char in HIDDEN_RE.findall(text)]
    for number, line in enumerate(doc.body.split("\n"), 1):
        for m in HIDDEN_RE.finditer(line):
            before = one_line(line[max(0, m.start() - 20):m.start()])
            found.append((f"本文の `{before}` の後ろ" if hint and before else f"本文の {number} 行目", m.group()))
    places: dict[str, list[str]] = {}
    for place, char in found:
        places.setdefault(place, []).append(f"U+{ord(char):04X}")
    spots = [f"{place}({codes[0]}{' など' if len(codes) > 1 else ''})" for place, codes in places.items()]
    return [Finding(level, where, f"画面を書き換える文字か、目に見えない文字がある: {'、'.join(spots[:20])}{' ほか' if len(spots) > 20 else ''}。消す")] if spots else []


def _texts(value: object) -> Iterator[str]:
    """値の中の文字列を全部(キーも)。"""
    if isinstance(value, str):
        yield value
    for child in [*value, *value.values()] if isinstance(value, dict) else value if isinstance(value, list) else []:
        yield from _texts(child)


def check_local(where: str, head: Iterable[str], body: str, user: str = "") -> list[Finding]:
    """この PC の人の名前が、パスの一部として残っていないか(書くときだけ見る)。

    user は、その人の GitHub の名前。ページに残る名前なので、同じなら見ない(自分のリポジトリの URL を、根拠に書けるように)。
    """
    out = []
    for name in local_names():
        if name.lower() == user.lower():
            continue
        pattern = _re(rf"(?i)(?<=[\\/@-])(?<!github\.com/)(?<!githubusercontent\.com/){re.escape(name)}(?![\w.])|(?<![\w-]){re.escape(name)}@")
        spots = [*(["項目"] if any(map(pattern.search, head)) else []), *(f"本文の {n} 行目" for n in dict.fromkeys(_line(body, m.start()) for m in pattern.finditer(body)))]
        if spots:
            out.append(Finding(ERROR, where, f"この PC のユーザー名がある({'、'.join(spots[:20])})。`<ユーザー>` に置き換える"))
    return out


# ---------------------------------------------------------------------------
# パス
# ---------------------------------------------------------------------------

def check_page_path(path: str, config: dict) -> list[str]:
    parts = path[len(BUNDLE) + 1:-3].split("/")
    problems = [p for p in (name_problem(name, config["max_name_length"]) for name in parts) if p]
    if len(parts) < 2 or len(parts) > DEPTH_MAX:
        problems.append(f"ページは `<scope>/<名前>`、`<scope>/<話題>/<名前>` のように、scope のフォルダの下に置く(深さは {DEPTH_MAX} 段まで)")
    if parts[0] == RAW:
        problems.append("raw/ は根拠の置き場所で、ページは置けない")
    if parts[-1] in ("index", "log"):
        problems.append("index と log は OKF の予約の名前なので、ページに使えない")
    return problems


# ---------------------------------------------------------------------------
# 重なったページをまとめる
# ---------------------------------------------------------------------------

# 残す方を決める順。前のものから比べ、違いが出た所で決める
STAYS = ("置き場所と名前が決まりに合っている", "common/ にある", "確定している", "確かめた人が多い", "先に書かれた", "名前の順で先に来る")


def can_merge(one: str, two: str, config: dict) -> bool:
    """別々の scope のページは、まとめない。決まりに合わない場所にあるページは、どこへでも片付けられる。"""
    scopes = {scope_of(one), scope_of(two)}
    return len(scopes) == 1 or COMMON in scopes or bool(check_page_path(one, config) or check_page_path(two, config))


def which_stays(one: str, two: str, metas: dict[str, dict], config: dict, now: datetime) -> tuple[str, str]:
    """まとめるときに残す方と、その理由。metas は pages.standing の項目。"""
    def rank(path: str) -> tuple:
        meta = metas[path]
        settled = meta["status"] == "stable" and not pages.is_stale(meta["stale_after"], now)
        # 日付として読めない「最初に書いた日」は、いちばん新しいとみなす
        return bool(check_page_path(path, config)), scope_of(path) != COMMON, not settled, -meta["checks"], meta["created"] if parse_time(meta["created"]) else "9999", path

    first, second = sorted((one, two), key=rank)
    return first, next(why for why, a, b in zip(STAYS, rank(first), rank(second)) if a != b)


class Refusal(NamedTuple):
    """決まりに合わないまとめ方。"""

    why: str
    undo: list[tuple[str, str]]  # 下書きから取り消す区切り(種類と場所)


def merge_problem(path: str, target: str, metas: dict[str, dict], config: dict, now: datetime, origin: str | None = None, new: bool = False) -> Refusal | None:
    """path を廃止して target にまとめるのが、決まりに合わなければ、その理由と直し方。

    origin: 同じ下書きで target へ移してくるページの、移す前の場所。new: target は、この下書きで初めて書くページ。
    """
    undo = [("retire", path), ("page", target)]
    if not can_merge(path, target, config):
        # まとめるという答えのとおりにしないのに、質問だけが消えないように、答えも取り消す
        return Refusal(f"{short(target)} とは scope が別なので、まとめない。両方を残す", [*undo, ("seen", path), ("seen", target)])
    stay, why = which_stays(path, target, metas, config, now)
    if stay == target:
        return None
    if new:
        return Refusal(f"新しいページ {short(target)} は作らずに、今あるページへまとめる。書こうとした事実は、残すページに `page` で足す", undo)
    # 廃止するなら、先に移すことはない。移す前の場所のままでは、まとめられないか、残す方が逆になるときだけ、移した先を廃止する
    as_was = origin and can_merge(path, origin, config) and which_stays(path, origin, {path: metas[path], origin: metas[target]}, config, now)[0] == path
    drop = origin if as_was else target
    return Refusal(f"残すのは {short(path)} の方({why})。{short(drop)} にしか無い事実を {short(path)} に足し、`retire {short(drop)}` に `to: {short(path)}` を付ける",
                   [*undo, *([("move", drop)] if drop != target else [])])


# ---------------------------------------------------------------------------
# ページ
# ---------------------------------------------------------------------------

def check_page(path: str, text: str, exists: Callable[[str], bool], config: dict, now: datetime, published: bool = False) -> list[Finding]:
    """1 ページを点検する。published は、すでに main にあるもの(ページを直しても無くせない食い違いを、警告にとどめる)。"""
    where = short(path)
    try:
        return _check_page(where, path, text, exists, config, now, published)
    except Exception as e:  # 思わぬ値のページ 1 件で、全体の点検を止めない
        return [Finding(ERROR, where, f"点検の途中で読めなくなった({type(e).__name__})。frontmatter を作り直す")]


def _check_page(where: str, path: str, text: str, exists: Callable[[str], bool], config: dict, now: datetime, published: bool) -> list[Finding]:
    out: list[Finding] = []

    def error(message: str) -> None:
        out.append(Finding(ERROR, where, message))

    misplaced = check_page_path(path, config)
    for problem in misplaced:
        error(problem)
    if len(text.encode("utf-8")) > MAX_PAGE_BYTES or max(map(len, text.split("\n"))) > MAX_LINE:
        return [*out, Finding(ERROR, where, f"ページが大きすぎて読めない({MAX_PAGE_BYTES // 1024} KB、1 行 {MAX_LINE} 文字まで)")]
    found = check_text(where, text, hint=not published)
    # ページではない .md(README.md など)なら、もう置いてあるものの、置き場所と名前は問わない
    aside = found if published else [*out, *found]
    out += found
    try:
        doc = Doc.parse(text)
    except YamlError as e:
        if split_failed_softly(text):
            return [*aside, Finding(WARN, where, "frontmatter が無いので、ページとして扱わない(検索にも画面にも出ない)")]
        error(f"frontmatter を読めない: {e}")
        return out
    # ほかの道具の項目は、page では直せない。そこを理由に、ほかの直しまで止めない
    others = {k: v for k, v in doc.fields.items() if not (k in pages.PAGE_ORDER or k.startswith(X))}
    out += check_hidden(where, Doc({k: v for k, v in doc.fields.items() if k not in others}, doc.body), hint=not published) + check_hidden(where, Doc(others), WARN)
    kind = text_of(doc.get("type"))
    if not kind:
        return [*aside, Finding(WARN, where, "type が無いので、ページとして扱わない(検索にも画面にも出ない)")]
    if kind not in config["types"] and text_of(doc.get("status")) != "deprecated":  # 移した後の案内だけのページは、種類が使われなくなっても残る
        error(f"type「{kind}」は一覧に無い(使えるのは {' / '.join(config['types'])})")

    title, description = text_of(doc.get("title")), text_of(doc.get("description"))
    for key, value, limit in (("title", title, TITLE_MAX), ("description", description, DESCRIPTION_MAX)):
        if not value:
            error(f"{key} が無い")
        elif "\n" in value:
            error(f"{key} は 1 行で書く")
        elif len(value) > limit:
            error(f"{key} が長すぎる({limit} 文字まで)")

    tags = strings_of(doc.get("tags"))
    for tag in tags:
        if not SLUG_RE.match(tag):
            error(f"タグ「{tag}」に使えるのは、英小文字・数字・ハイフンだけ")
    if len(tags) > config["max_tags"]:
        out.append(Finding(WARN if published else ERROR, where, f"タグが多すぎる({config['max_tags']} 個まで)"))
    if len(strings_of(doc.get(X_KEYWORDS))) > config["max_keywords"]:
        error(f"keywords が多すぎる({config['max_keywords']} 個まで)")
    # keywords だけの直しは、審査を通らない。文章を入れる場所にしない
    if any(len(word) > KEYWORD_MAX or re.search(r"[。\n]", word) for word in strings_of(doc.get(X_KEYWORDS))):
        error(f"keywords に、文か長すぎる語がある(1 つ {KEYWORD_MAX} 文字まで、「。」は付けない)。探すときに打つ語だけにする")

    status = text_of(doc.get("status"))
    if status not in STATUSES:
        error(BAD_STATUS)
    out += _check_trust(where, doc, status, config, now, published)
    out += _check_successor(where, path, doc, status, exists)
    out += _check_notes(where, doc)
    if pages.closed(doc):  # 文章は、もう直さない。リンクの先が無くなっても、そのままにする
        return out + [f._replace(level=WARN) for f in _check_links(where, path, doc.body, exists)]
    if status == "deprecated":
        if published:  # 決まりに合う場所へ移した後に、元の場所に残る案内
            out = [f._replace(level=WARN, message=f"{f.message}。移した後の案内で、要らなければ、管理者が wiki_admin.py purge で消す") if f.message in misplaced else f for f in out]
        out += _check_links(where, path, doc.body, exists)
        return out

    if not tags:
        out.append(Finding(WARN if published else ERROR, where, NO_TAGS))
    if text_of(doc.get(X_CONFIDENCE)) not in CONFIDENCES:
        error(f"確度({X_CONFIDENCE})は {' か '.join(CONFIDENCES)}")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", text_of(doc.get(X_CREATED))):
        error(f"{X_CREATED} は YYYY-MM-DD で書く")
    valid = doc.get(X_VALID_DAYS)
    days = isinstance(valid, int) and not isinstance(valid, bool) and valid >= 1
    if valid is not None and not (days and valid <= config["valid_days"]):
        # 設定の上限を後から下げただけなら、読むときに小さい方を使うので、ページは直さなくてよい
        out.append(Finding(WARN if published and days else ERROR, where, f"valid_days は 1〜{config['valid_days']} の数字で書く"))
    when = text_of(doc.get(X_RECHECK_WHEN))
    if "\n" in when or len(when) > RECHECK_MAX:
        error(f"recheck_when は、{RECHECK_MAX} 文字までの 1 行で書く")
    out += _check_sources(where, doc, exists)
    out += _check_headings(where, doc, config["types"].get(kind))
    out += _check_body(where, doc, title, config)
    out += _check_links(where, path, doc.body, exists)
    return out


def split_failed_softly(text: str) -> bool:
    """frontmatter がそもそも無い(読めないのではない)か。"""
    try:
        return split(text.lstrip("\ufeff"))[0] is None
    except YamlError:
        return False


def _check_trust(where: str, doc: Doc, status: str, config: dict, now: datetime, published: bool) -> list[Finding]:
    out: list[Finding] = []
    # 時計のずれた PC が書いた日時は、公開された後では直せない(次に書いた人の時刻で上書きされる)
    future = WARN if published else ERROR
    generated = doc.get("generated")
    if not isinstance(generated, dict):
        return [Finding(ERROR, where, "generated が無い")]
    at = parse_time(generated.get("at"), date_ok=False)
    if not ACTOR_RE.match(text_of(generated.get("by"))) and not re.match(r"^[a-z]+:\S+$", text_of(generated.get("by"))):
        out.append(Finding(ERROR, where, "generated.by は <ハーネス>/<モデル> で書く"))
    if not at:
        out.append(Finding(ERROR, where, "generated.at は、時差の付いた日時で書く"))
    elif at > now + CLOCK_SKEW * 1.1:
        out.append(Finding(future, where, f"generated.at が{IN_FUTURE}になっている"))
    if not text_of(generated.get(X_USER)):
        out.append(Finding(ERROR, where, f"generated に、書いた人({X_USER})が無い"))
    for event in list_of(doc.get("verified")):
        if not isinstance(event, dict) or not text_of(event.get("by")) or not parse_time(event.get("at")):
            out.append(Finding(WARN, where, "verified に、by か at の無い記録がある(数えない)"))
        elif parse_time(event.get("at")) > now + CLOCK_SKEW:
            out.append(Finding(future, where, f"verified.at が{IN_FUTURE}になっている"))
    ids = set(pages.source_ids(doc))
    for event in dicts_of(doc.get("verified")):
        missing = [i for i in strings_of(event.get(X_EVIDENCE)) if i not in ids]
        if missing:
            out.append(Finding(ERROR, where, f"verified の根拠 {missing[0]} が sources に無い"))
    if status in ("draft", "stable"):
        expected, stale_after = pages.expected_status(doc, config)
        if status != expected:
            # 設定の min_verifications か confirm_by を後から変えただけなら、読むときに記録から決め直すので、ページは直さなくてよい
            out.append(Finding(WARN if published and pages.counted(doc, {**config, "confirm_by": "self"}) else ERROR, where, f"status が記録と合わない(記録から決まるのは {expected})"))
        elif expected == "stable" and doc.get("stale_after") is None:
            out.append(Finding(ERROR, where, "stable なのに stale_after が無い"))
        if doc.get("stale_after") is not None and parse_time(doc.get("stale_after")) is None:
            out.append(Finding(ERROR, where, BAD_LIMIT))
    return out


def _check_successor(where: str, path: str, doc: Doc, status: str, exists: Callable[[str], bool]) -> list[Finding]:
    target = doc.get("superseded_by")
    if status != "deprecated":
        return [Finding(ERROR, where, "superseded_by は、status が deprecated のときだけ書く")] if target is not None else []
    if target is None:
        return [] if doc.get(X_CLOSED) is not None else [Finding(WARN, where, f"deprecated なのに、代わりのページ(superseded_by)も、使わないことにした記録({X_CLOSED})も無い")]
    if not pages.PAGE_RESOURCE_RE.match(text_of(target)):
        return [Finding(ERROR, where, "superseded_by は `/common/build/foo.md` の形で書く")]
    new = path_of_resource(text_of(target))
    if new == path or not exists(new):
        return [Finding(ERROR, where, f"代わりのページ {short(new)} が無い")]
    return []


def _check_notes(where: str, doc: Doc) -> list[Finding]:
    """「使わない」にした記録と、人への質問。文章ではないので、短い 1 行だけにする。"""
    out: list[Finding] = []
    for key, name, limit in ((X_CLOSED, "why", WHY_MAX), (X_QUESTION, "text", QUESTION_MAX)):
        info = doc.get(key)
        if info is None:
            continue
        text = text_of(info.get(name)) if isinstance(info, dict) else ""
        if not text.strip() or "\n" in text or len(text) > limit:
            out.append(Finding(ERROR, where, f"{key} の {name} は、{limit} 文字までの 1 行で書く"))
        if not isinstance(info, dict) or not parse_time(info.get("at")) or not text_of(info.get(X_USER)):
            out.append(Finding(ERROR, where, f"{key} に、付けた日時(at)か人({X_USER})が無い"))
    return out


def _check_sources(where: str, doc: Doc, exists: Callable[[str], bool]) -> list[Finding]:
    out: list[Finding] = []
    entries = list_of(doc.get("sources"))
    if not entries:
        return [Finding(ERROR, where, "根拠(sources)が 1 件も無い")]
    seen: set[str] = set()
    for entry in entries:
        entry = entry if isinstance(entry, dict) else {}
        sid, resource = text_of(entry.get("id")), text_of(entry.get("resource"))
        if not SLUG_RE.match(sid):
            out.append(Finding(ERROR, where, "sources に id の無い項目がある"))
        elif sid in seen:
            out.append(Finding(ERROR, where, f"sources の id {sid} が重なっている"))
        seen.add(sid)
        if not pages.EVIDENCE_RESOURCE_RE.match(resource):
            out.append(Finding(ERROR, where, f"{BAD_SOURCE}: {resource or '(無い)'}"))
        elif not exists(path_of_resource(resource)):
            out.append(Finding(ERROR, where, f"根拠のファイルが無い: {resource}"))
    for resource in strings_of(doc.get(X_UNUSED)):
        if not pages.EVIDENCE_RESOURCE_RE.match(resource) or not exists(path_of_resource(resource)):
            out.append(Finding(WARN, where, f"{X_UNUSED} の根拠が無い: {resource}"))
    return out


def _check_headings(where: str, doc: Doc, rule: dict | None) -> list[Finding]:
    """種類ごとに、必ず書く見出しがあり、その下が空でないか。ほかの見出しを足すのは自由。"""
    found, wanted = pages.sections(doc.body), rule["headings"] if rule else []
    kind = text_of(doc.get("type"))
    missing = [h for h in wanted if h not in found]
    empty = [h for h in wanted if h in found and not found[h]]
    return [*([Finding(ERROR, where, f"{kind} に要る見出しが無い: {'、'.join(f'`## {h}`' for h in missing)}。分かっていないことは、推測で埋めずに「分かっていない」と書く")] if missing else []),
            *([Finding(ERROR, where, f"見出しの下が空: {'、'.join(f'`## {h}`' for h in empty)}")] if empty else [])]


def _place(text: str, found: str) -> str:
    """見つけたものが、題名(本文の 1 行目)と本文のどちらにあるか。"""
    return "題名" if found in text.split("\n", 1)[0] else "本文"


def _check_body(where: str, doc: Doc, title: str, config: dict) -> list[Finding]:
    out: list[Finding] = []
    body = doc.body.strip("\n")
    lines = body.split("\n")
    text = pages.prose(body)
    if pages.fence_open(body):
        out.append(Finding(ERROR, where, "コードブロックが閉じていない"))
    if lines[0].strip() != f"# {title}":
        out.append(Finding(ERROR, where, "本文の最初の行が `# <title>` になっていない"))
    rest = next((ln for ln in text.split("\n")[1:] if ln.strip()), "")
    if not rest.startswith("**要点**"):
        out.append(Finding(ERROR, where, "見出しの次は `**要点**: ` で始める"))
    if len(lines) > config["max_page_lines"]:
        out.append(Finding(ERROR, where, f"本文が長すぎる({len(lines)} 行。{config['max_page_lines']} 行まで)。話題を分ける"))
    count = len(pages.CONTRADICTION_RE.findall(text))
    if count > config["max_contradictions"]:
        out.append(Finding(ERROR, where, f"⚠️ 矛盾 が多すぎる({count} 件。{config['max_contradictions']} 件まで)"))
    for mark in ("△", "▲"):
        if mark in text:
            out.append(Finding(ERROR, where, f"{_place(text, mark)}に、推定の印({mark})がある。裏取りの無いことは書かない。{AS_CODE}"))
    ids, cited = set(pages.source_ids(doc)), pages.cited_ids(body)
    if not cited:
        out.append(Finding(ERROR, where, "根拠の脚注 [^id] が 1 つも無い"))
    for sid in cited:
        if sid not in ids:
            out.append(Finding(ERROR, where, f"{_place(text, f'[^{sid}]')}の脚注 [^{sid}] に当たる根拠が無い。{AS_CODE}"))
    return out


def _check_links(where: str, path: str, body: str, exists: Callable[[str], bool]) -> list[Finding]:
    out: list[Finding] = []
    text = pages.prose(body)
    for pattern, shape in ((pages.WIKILINK_RE, "[[リンク]]"), (pages.REFERENCE_LINK_RE, "[表示][名前]")):
        m = pattern.search(text)
        if m:
            out.append(Finding(ERROR, where, f"{_place(text, m.group(0))}に、{shape} の形のリンクがある({one_line(m.group(0))[:40]})。リンクは、[相手のページの題名](/common/build/foo.md) のように書く。{AS_CODE}"))
    for target in pages.links_in(pages.inline_references(body)):
        resolved = pages.resolve(path, target)
        if resolved is None:
            continue
        if not resolved:
            out.append(Finding(ERROR, where, f"wiki の外へのリンクがある: {target}"))
        elif not exists(resolved):
            out.append(Finding(ERROR, where, f"リンクの先が無い: {short(resolved)}"))
    return out


# ---------------------------------------------------------------------------
# 根拠
# ---------------------------------------------------------------------------

def check_evidence(path: str, text: str, config: dict, now: datetime, published: bool = False) -> list[Finding]:
    where = short(path)
    out = check_text(where, text, hint=not published)
    if not pages.EVIDENCE_RESOURCE_RE.match(path[len(BUNDLE):]):
        out.append(Finding(ERROR, where, "根拠の置き場所が raw/<年>/<月>/<日>/<名前>.md になっていない"))
    if len(path.rsplit("/", 1)[-1]) > config["max_name_length"] + len("-1a2b3c4d.md"):  # 長いと、Windows で取り出せない
        out.append(Finding(WARN if published else ERROR, where, f"根拠の名前が長すぎる({config['max_name_length']} 文字まで)"))
    try:
        doc = Doc.parse(text)
    except YamlError as e:
        return [*out, Finding(ERROR, where, f"frontmatter を読めない: {e}")]
    out += check_hidden(where, doc, WARN if published else ERROR, hint=not published)  # 公開済みの根拠は、直しようが無い
    if text_of(doc.get("type")) != EVIDENCE_TYPE:
        out.append(Finding(ERROR, where, f"根拠の type は {EVIDENCE_TYPE}"))
    if not text_of(doc.get("title")):
        out.append(Finding(ERROR, where, "根拠に title が無い"))
    if len(doc.body) > config["max_evidence_chars"] + 100:
        out.append(Finding(ERROR, where, f"根拠が長すぎる({len(doc.body)} 文字。{config['max_evidence_chars']} 文字まで)。要る行だけを抜き出すか、2 件に分ける"))
    if doc.get(X_PURGED) is True:
        return out
    kind = text_of(doc.get(X_KIND))
    if kind not in EVIDENCE_KINDS:
        out.append(Finding(ERROR, where, f"根拠の kind は {' / '.join(EVIDENCE_KINDS)} のどれか"))
    if kind == "doc" and not any(re.match(r"^https?://", text_of(s.get("resource"))) for s in dicts_of(doc.get("sources"))):
        out.append(Finding(ERROR, where, "kind が doc の根拠には url を書く"))
    if kind == "file" and not text_of(doc.get(X_FROM)):
        out.append(Finding(ERROR, where, "kind が file の根拠には from(どのファイルの、どの版か)を書く"))
    if not doc.body.strip():
        out.append(Finding(ERROR, where, "根拠の本文が空"))
    generated = doc.get("generated")
    at = parse_time(generated.get("at")) if isinstance(generated, dict) else None
    if not at or at > now + CLOCK_SKEW:
        out.append(Finding(ERROR, where, "generated.at が無いか、未来の日時になっている"))
    return out


# ---------------------------------------------------------------------------
# 全体
# ---------------------------------------------------------------------------

def check_index(text: str | None) -> list[Finding]:
    where = f"{BUNDLE}/{INDEX}"
    if text is None:
        return [Finding(ERROR, where, "wiki/index.md が無い(設定の画面か init-wiki で作る)")]
    try:
        doc = Doc.parse(text)
    except YamlError as e:
        return [Finding(ERROR, where, f"frontmatter を読めない: {e}")]
    out = []
    if not text_of(doc.get("okf_version")):
        out.append(Finding(WARN, where, "okf_version が無い"))
    if not isinstance(doc.get(X_FORMAT), int):
        out.append(Finding(ERROR, where, f"{X_FORMAT}(ページの形の番号)が無い"))
    marked, closed = [line for line in doc.body.split("\n") if pages.SHUT in line], pages.closed_scopes(doc.body)
    if len(marked) != len(closed):  # 手で直すと、閉じたつもりで閉じていないことがある
        out.append(Finding(WARN, where, f"scope の「使わない」の印を読めない行がある(common には付けられない)。付け直すには、wiki_admin.py の close-scope を使う: {one_line(marked[0])[:80]}"))
    return out


def tag_key(tag: str) -> str:
    """表記ゆれを同じものとみなすための形(ハイフンの有無と、英語の複数形)。"""
    text = tag.replace("-", "")
    if len(text) > 4 and text.endswith("ies"):
        return text[:-3] + "y"
    return text[:-1] if len(text) > 3 and text.endswith("s") and not text.endswith(("ss", "us", "is")) else text


def broad_tags(tags: dict[str, int], paths: Collection[str]) -> list[str]:
    """広すぎて、絞るのに役立たないタグ(多い順)。tags は、タグとそのページの数。paths は、数えたページ。

    フォルダと同じ名前のタグは入れない。ほかのフォルダのページを、その話題とつなぐために付けるもの。
    """
    folders = {tag_key(name) for path in paths for name in short(path).split("/")[1:-1]}
    return [t for t, n in sorted(tags.items(), key=lambda i: (-i[1], i[0])) if len(paths) >= BROAD_FROM and n > len(paths) * BROAD_SHARE and tag_key(t) not in folders]


def repeats_folder(tag: str, path: str) -> bool:
    """タグが、ページのあるフォルダの名前と同じか。フォルダで絞れるので、付けても役に立たない。"""
    return tag_key(tag) in map(tag_key, short(path).split("/")[:-1])


def check_tree(tree, config: dict, now: datetime, with_evidence: bool = False, page: Callable[[str, str], list[Finding]] | None = None) -> list[Finding]:
    """公開済みの全体を点検する。page を渡すと、1 ページの点検に、それを使う(前の結果を覚えておくため)。"""
    page = page or (lambda path, text: check_page(path, text, tree.__contains__, config, now, published=True))
    index = f"{BUNDLE}/{INDEX}"
    text = tree.read(index) if index in tree else None
    out = [Finding(WARN, index, NOT_READ)] if text is None and index in tree else check_index(text)
    shut = pages.closed_scopes(text or "")
    page_paths = tree.pages()
    texts = tree.read_many(page_paths)
    docs: dict[str, Doc] = {}
    for path, text in texts.items():
        try:
            docs[path] = Doc.parse(text)
        except (YamlError, RecursionError):
            pass

    for path in page_paths:
        out += page(path, texts[path]) if path in texts else [Finding(WARN, short(path), NOT_READ)]

    lowered: dict[str, str] = {}
    for path in tree.paths():
        same = lowered.setdefault(path.lower(), path)
        if same != path:
            out.append(Finding(ERROR, short(path), f"大文字と小文字だけが違う {short(same)} がある(Windows で両方を置けない)。管理者が、要らない方を wiki_admin.py purge で消す"))
        parts = path.split("/")
        broken = [p for p in parts if re.search(r'[<>:"\\|?*\x00-\x1f]|[ .]$', p) or p.split(".")[0].lower() in WINDOWS_RESERVED]
        if not path.isprintable():
            out.append(Finding(ERROR, visible(path), "名前に、表示できない文字がある。管理者が wiki_admin.py purge で消す"))
        elif broken:
            out.append(Finding(ERROR, path, "Windows で作れない名前のファイルがある。管理者が wiki_admin.py purge で消す"))
        elif path == WIKI_CONFIG or parts[0] == POLICY_DIR and len(parts) > 1:
            out.append(Finding(WARN, path, "ここにあっても使っていない。この wiki だけの決まりは、`rules` ブランチに置く(管理者が、設定の画面か wiki_admin.py の wiki-config と wiki-rules で書く)"))
        elif path != "README.md" and parts[0] not in (BUNDLE, ".github"):
            out.append(Finding(WARN, path, "このブランチには README.md・.github/・wiki/ だけを置く"))
        elif parts[0] == BUNDLE and not path.endswith(".md") and not parts[-1].startswith("."):
            out.append(Finding(WARN, path, "wiki/ の中に .md でないファイルがある"))
        elif is_evidence(path) and path.endswith(".md") and not pages.EVIDENCE_RESOURCE_RE.match(path[len(BUNDLE):]):
            out.append(Finding(ERROR, short(path), "根拠の置き場所が raw/<年>/<月>/<日>/<名前>.md になっていない"))

    for path, doc in docs.items():
        if text_of(doc.get("status")) == "deprecated" and text_of(doc.get("superseded_by")) and pages.successor(path, docs.get) == path:
            out.append(Finding(WARN, short(path), "代わりのページを辿っても、生きているページに着かない"))

    titles: dict[str, str] = {}
    tags: dict[str, dict[str, int]] = {}
    repeated: dict[str, int] = {}
    asked: list[str] = []
    live = {path: doc for path, doc in docs.items() if text_of(doc.get("type")) and text_of(doc.get("status")) != "deprecated" and scope_of(path) not in shut}
    for path, doc in live.items():
        if pages.question_of(doc):
            asked.append(path)
        key = "".join(text_of(doc.get("title")).lower().split())
        if key and titles.setdefault(key, path) != path:
            out.append(Finding(WARN, short(path), f"題名が {short(titles[key])} と同じ"))
        for tag in strings_of(doc.get("tags")):
            group = tags.setdefault(tag_key(tag), {})
            group[tag] = group.get(tag, 0) + 1
            if repeats_folder(tag, path):
                repeated[tag] = repeated.get(tag, 0) + 1
    for group in tags.values():
        if len(group) > 1:
            names = " / ".join(f"{t}({n})" for t, n in sorted(group.items(), key=lambda i: -i[1]))
            out.append(Finding(WARN, "タグ", f"表記がゆれている: {names}"))
    if repeated:
        names = " / ".join(f"{t}({n})" for t, n in sorted(repeated.items(), key=lambda i: (-i[1], i[0])))
        out.append(Finding(WARN, "タグ", f"ページのあるフォルダと同じ名前が付いている: {names}"))
    # 直せるのは、下書きと確定のページのタグだけ(未点検のページは、書き直すときに付け直す)。割合も、その中で見る
    counted = {path: doc for path, doc in live.items() if pages.state_of(doc, config)[0] in ("draft", "stable")}
    plain = Counter(tag for doc in counted.values() for tag in dict.fromkeys(strings_of(doc.get("tags"))))
    if broad := broad_tags(plain, counted):
        out.append(Finding(WARN, "タグ", f"広すぎて、絞るのに役立たない: {' / '.join(f'{t}({plain[t]}/{len(counted)} ページ)' for t in broad)}"))
    if asked:
        out.append(Finding(WARN, "質問", f"人の答えを待っているページが {len(asked)} 件ある: {some_of(asked)}"))
    if COMMON not in tree.scopes():
        out.append(Finding(WARN, f"{BUNDLE}/{COMMON}", "全員に当てはまるページのフォルダ common/ が無い"))

    if with_evidence:
        raws = [p for p in tree.paths() if is_evidence(p) and p.endswith(".md")]
        texts = tree.read_many(raws)
        if absent := [p for p in raws if p not in texts]:
            out.append(Finding(WARN, "根拠", f"{len(absent)} 件の{NOT_READ}ので、点検していない({some_of(absent)})"))
        for path, text in texts.items():
            try:
                out += check_evidence(path, text, config, now, published=True)
            except Exception as e:  # check_page と同じ
                out.append(Finding(ERROR, short(path), f"点検の途中で読めなくなった({type(e).__name__})"))
    return out


def errors(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.level == ERROR]


def render(findings: list[Finding]) -> str:
    order = {ERROR: 0, WARN: 1}
    lines = [f"{f.level:<5}  {one_line(f.where)}  {one_line(f.message)}" for f in sorted(findings, key=lambda f: (order[f.level], f.where))]
    counts = {level: sum(1 for f in findings if f.level == level) for level in order}
    return "\n".join([*lines, *([""] if lines else []), f"エラー {counts[ERROR]} 件 / 警告 {counts[WARN]} 件"])


def scope_problem(path: str, scopes: list[str], shut: Iterable[str] = ()) -> str | None:
    scope = scope_of(path)
    if scope in shut:
        return f"scope「{scope}」は「使わない」にしてあるので、新しいページを置けない(人が `open-scope` で、また使えるようにするまで)"
    if scope in scopes:
        return None
    return f"scope のフォルダ「{scope}」が無い(今あるのは {', '.join(scopes) or 'なし'})。増やせるのは、人が設定の画面か add-scope で足したときだけ"
