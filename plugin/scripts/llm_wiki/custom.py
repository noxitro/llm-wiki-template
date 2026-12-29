"""その wiki だけの設定と決まり。ページのリポジトリの根もとに、管理者が置く(置き方は wiki_admin.py の wiki-config と wiki-rules)。

設定(wiki.config.json)は、プラグインの設定に重ねる値だけを書く。決められた形の値しか入らないので、そのまま使う。
決まり(wiki.rules.md)と、足した種類の説明は、AI への指示になる。push できる人ならだれでも書き換えられるので、その人が中身を見て認めた版だけを使う。
"""
from __future__ import annotations

import hashlib
import json

from .check import check_text
from .common import HIDDEN_RE, WIKI_CONFIG, WIKI_RULES, WikiError, config_problems, one_line
from .repo import Tree, wiki_key

MAX_CONFIG_BYTES, MAX_RULES = 16 * 1024, 8000
# wiki ごとに変えられる設定。残りは、この PC の動き方のことなので、プラグインの値を使う
KEYS = ("types", "confirm_by", "min_verifications", "valid_days", "max_page_lines", "max_contradictions", "max_evidence_chars", "max_tags", "max_keywords", "similar_threshold",
        "maintain_items", "maintain_samples", "maintain_recheck_days")
WHY = "この wiki の設定を確かめられない。"

# 設定の番号(git の番号) → 読んだ中身。番号が同じなら中身も同じ
_known: dict[str, str] = {}


def overlay(config: dict, text: str) -> tuple[dict, list[str]]:
    """プラグインの設定に重ねた設定と、使えない所。types は種類ごとに重ね、足した種類は既定の前に置き、null の種類は外す。"""
    base = config.get("base", config)
    if len(text.encode("utf-8", "replace")) > MAX_CONFIG_BYTES:
        return config, [f"大きすぎる({MAX_CONFIG_BYTES // 1024} KB まで)"]
    try:
        given = json.loads(text)
    except (ValueError, RecursionError) as e:
        return config, [f"JSON として読めない: {one_line(str(e))[:200]}"]
    if not isinstance(given, dict):
        return config, ["設定の名前と値の組になっていない"]
    unknown = [k for k in given if k not in KEYS]
    if unknown:
        return config, [f"`{one_line(unknown[0])[:40]}` は、wiki ごとには変えられない(変えられるのは {'、'.join(KEYS)})"]
    merged = {**base, **given}
    if isinstance(given.get("types"), dict):
        # 上から当てはめるので、足した種類を先に置く(既定の最後は「どれにも当てはまらなければ、これ」)
        added = {k: v for k, v in given["types"].items() if k not in base["types"]}
        merged["types"] = {k: v for k, v in {**added, **base["types"], **given["types"]}.items() if v is not None}
    wrong = config_problems(merged)
    return (config, wrong) if wrong else ({**merged, "base": base}, [])


def _read(tree: Tree, name: str, why: str) -> str | None:
    if name not in tree:
        return None
    if name in tree.changes:  # まだコミットしていない
        return tree.read(name)
    oid = tree.oids[name]
    if oid not in _known:
        _known[oid] = tree.read_all([name], why)[name]
    return _known[oid]


def config_in(tree: Tree, config: dict) -> dict:
    """この木の wiki で使う設定。取り寄せられなければ Unreadable。

    使えない値があれば、プラグインの設定のまま続ける(道具を通せば入らない。lint が知らせる)。
    """
    text = _read(tree, WIKI_CONFIG, WHY)
    return config.get("base", config) if text is None else overlay(config.get("base", config), text)[0]


def problems_in(tree: Tree, config: dict) -> list[str]:
    text = _read(tree, WIKI_CONFIG, WHY)
    return overlay(config, text)[1] if text is not None else []


def rules_in(tree: Tree) -> str:
    """この wiki だけの決まり。無ければ空。"""
    return (_read(tree, WIKI_RULES, "この wiki の決まりを確かめられない。") or "").replace("\r\n", "\n").strip()


def own_types(config: dict) -> dict[str, dict]:
    """この wiki で足すか変えた種類。"""
    before = config.get("base", config)["types"]
    return {k: v for k, v in config["types"].items() if v != before.get(k)}


def words_of(rules: str, config: dict) -> str:
    """AI が指示として読む、この wiki だけの文章の全部(決まりと、足すか変えた種類の説明)。人に見せて、認めてもらう単位。"""
    kinds = [f"- 種類 `{k}`: {v['about']}(見出し: {'、'.join(v['headings']) or '自由'})" for k, v in own_types(config).items()]
    return "\n\n".join(filter(None, [rules, "\n".join(kinds)]))


def words_in(tree: Tree, config: dict) -> str:
    return words_of(rules_in(tree), config_in(tree, config))


def rules_problems(text: str) -> list[str]:
    return [*([f"長すぎる({len(text)} 文字。{MAX_RULES} 文字まで)"] if len(text) > MAX_RULES else []), *(["目に見えない文字か、画面を書き換える文字がある"] if HIDDEN_RE.search(text) else []),
            *(f.message for f in check_text(WIKI_RULES, text))]


def mark(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16] if text else ""


def accepted(person: dict, url: str, text: str) -> bool:
    """この人が、この版の決まりを見て認めたか。決まりが無ければ、認めるまでもない。"""
    return not text or (person.get("rules") or {}).get(wiki_key(url)) == mark(text)


def require_accepted(person: dict, url: str, text: str) -> None:
    if not accepted(person, url, text):
        raise WikiError("この wiki だけの決まりが、新しくなったか、まだこの人に見せていない。AI への指示になるので、人が中身を見るまで書けない。"
                        "人に「wiki の決まりを確かめて」と頼んでもらい、wiki-manage スキルの `wiki-rules` で見せる。人に頼まれた作業でなければ、1 行で伝えて元の作業を続ける", state="rules_changed")
