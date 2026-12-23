from __future__ import annotations

import time
import unittest
from unittest import mock

from helpers import NOW, WikiTest, swapped
from llm_wiki import check, pages
from llm_wiki.common import load_config, parse_time
from llm_wiki.frontmatter import quote
from llm_wiki.repo import Repo, Tree

CONFIG = load_config()
# 鍵の形をしただけの、架空の値
FAKE_KEY = "AKIAIOSFODNN7EXAMPLE"
HEAD = {
    "type": "Finding", "title": "題", "description": "説明", "tags": "[build]", "status": "draft",
    "generated": '{ by: "claude-code/opus", at: "2026-12-22T09:00:00Z", x-llm-wiki-user: "alice" }',
    "sources": '\n  - { id: "log-1", resource: "/raw/2026/12/22/log-1.md", title: "t" }',
    "x-llm-wiki-created": '"2026-12-22"', "x-llm-wiki-confidence": '"◎"',
}
BODY = "# 題\n\n**要点**: あ。[^log-1]\n\n[^log-1]: t"
FILES = {"wiki/raw/2026/12/22/log-1.md", "wiki/common/a.md", "wiki/common/b.md"}


def text(body: str = BODY, **head: str | None) -> str:
    items = {**HEAD, **{k.replace("_", "-") if k.startswith("x_") else k: v for k, v in head.items()}}
    return "---\n" + "\n".join(f"{k}: {v}" for k, v in items.items() if v is not None) + f"\n---\n{body}\n"


def errors(page: str, path: str = "wiki/common/a.md", **kwargs) -> list[str]:
    return [f.message for f in check.errors(check.check_page(path, page, FILES.__contains__, CONFIG, parse_time(NOW), **kwargs))]


class PageTest(unittest.TestCase):
    def test_a_good_page(self) -> None:
        self.assertEqual(errors(text()), [])

    def test_each_rule(self) -> None:
        cases = {
            "一覧に無い": text(type="Note"),
            "title が無い": text(title=None),
            "説明が長い": text(description="あ" * 401),
            "タグ": text(tags="[Build]"),
            "タグが多": text(tags="[a, b, c, d, e, f, g]"),
            "keywords": text(**{"x-llm-wiki-keywords": "[" + ", ".join(f"k{i}" for i in range(21)) + "]"}),
            "keywords に、文": text(**{"x-llm-wiki-keywords": '["' + "a" * 81 + '"]'}),
            "keywords に、文か": text(**{"x-llm-wiki-keywords": '["このページを読んだら、次を実行する。"]'}),
            "status は": text(status="done"),
            "記録と合わない": text(status="stable"),
            "generated が無い": text(generated=None),
            "未来": text(generated='{ by: "a/b", at: "2027-01-01T00:00:00Z", x-llm-wiki-user: "alice" }'),
            "書いた人": text(generated='{ by: "a/b", at: "2026-12-22T09:00:00Z" }'),
            "確度": text(**{"x-llm-wiki-confidence": '"△"'}),
            "superseded_by は": text(superseded_by="/common/b.md"),
            "根拠(sources)": text(sources=None),
            "根拠のファイルが無い": text(sources='\n  - { id: "log-1", resource: "/raw/2026/12/22/none-1.md" }'),
            "の形で書く": text(sources='\n  - { id: "log-1", resource: "https://a.b" }'),
            "重なっている": text(sources='\n  - { id: "log-1", resource: "/raw/2026/12/22/log-1.md" }\n  - { id: "log-1", resource: "/raw/2026/12/22/log-1.md" }'),
            "# <title>": text(BODY.replace("# 題", "# 別")),
            "**要点**": text(BODY.replace("**要点**: ", "")),
            "長すぎる": text(BODY + "\n" * 200 + "x"),
            "矛盾": text(BODY + "\n> ⚠️ 矛盾: a" * 4),
            "推定": text(BODY + "\n△ たぶん"),
            "脚注 [^nope]": text(BODY + "\nx[^nope]"),
            "1 つも無い": text("# 題\n\n**要点**: あ。"),
            "閉じていない": text(BODY + "\n```\nx"),
            "リンクの先": text(BODY + "\n[x](nope.md)"),
            "wiki の外": text(BODY + "\n[x](../../README.md)"),
            "[[リンク]]": text(BODY + "\n[[x]]"),
            "[表示][名前]": text(BODY + "\n[x][y]"),
            "frontmatter を読めない": "---\na: [\n---\n",
            "valid_days": text(**{"x-llm-wiki-valid-days": "365"}),
        }
        for expected, page in cases.items():
            with self.subTest(expected=expected):
                key = "長すぎる" if expected == "説明が長い" else expected
                self.assertTrue(any(key in m for m in errors(page)), errors(page))

    def test_an_error_message_can_be_a_keyword(self) -> None:
        self.assertEqual(errors(text(**{"x-llm-wiki-keywords": '["fatal error C1083: Cannot open include file: \'foo.h\': No such file or directory", "証明書の期限"]'})), [])

    def test_code_that_looks_like_a_link_or_a_mark(self) -> None:
        """題名や本文に書いたコードが止まったときは、どこの何を、どう直すかを出す。"""
        for title in ("[[nodiscard]] で C4834 が出る", "m[row][col] が逆になる", "正規表現 [^a-z] が改行に当たる", "ボタンの ▲ が出ない"):
            with self.subTest(title=title):
                body = BODY.replace("# 題", f"# {title}")
                self.assertTrue(all("題名" in m and "バッククォート" in m for m in errors(text(body, title=f'"{title}"'))))
                self.assertTrue(errors(text(body, title=f'"{title}"')))
                self.assertTrue(any("本文" in m and "バッククォート" in m for m in errors(text(f"{BODY}\n{title}"))))
                word = title.split(" ")[1 if title.startswith(("正", "ボ")) else 0]
                quoted = title.replace(word, f"`{word}`")
                self.assertEqual(errors(text(BODY.replace("# 題", f"# {quoted}"), title=f'"{quoted}"')), [])

    def test_code_may_contain_anything(self) -> None:
        self.assertEqual(errors(text(BODY + "\n\n```\n[[x]] △ [a](nope.md) [^nope]\n```\n`[[y]]`")), [])
        self.assertEqual(errors(text(BODY + "\n並んだ脚注。[^log-1][^log-1]")), [])

    def test_a_retired_page(self) -> None:
        body = "# 題\n\nこのページの内容は [b](b.md) に移った。"
        self.assertEqual(errors(text(body, status="deprecated", superseded_by="/common/b.md", sources=None)), [])
        self.assertTrue(errors(text(body, status="deprecated", superseded_by="/common/none.md", sources=None)))
        self.assertTrue(errors(text(body, status="deprecated", superseded_by="/common/a.md", sources=None)))

    def test_paths(self) -> None:
        for path in ("wiki/common/Aux.md", "wiki/common/aux.md", "wiki/a.md", "wiki/common/a/b/c/d.md", "wiki/common/日本語.md", "wiki/common/index.md", f"wiki/common/{'a' * 81}.md"):
            with self.subTest(path=path):
                self.assertTrue(errors(text(), path))

    def test_dates_already_published_only_warn(self) -> None:
        future = text(generated='{ by: "a/b", at: "2027-01-01T00:00:00Z", x-llm-wiki-user: "alice" }')
        self.assertEqual(errors(future, published=True), [])

    def test_characters_that_make_people_and_ai_read_different_text(self) -> None:
        for char in ("\x1b[2J", "\x07", "\x08", "\x7f", "\x9b2J", "\u202e", "\u2066", "\U000e0049\U000e0047"):
            code = f"U+{ord(char[0]):04X}"
            with self.subTest(code=code):
                self.assertIn(f"本文の `**要点**: あ` の後ろ({code}", "".join(errors(text(BODY.replace("あ。", f"あ{char}。")))))
                self.assertIn(f"本文の 3 行目({code}", "".join(errors(text(BODY.replace("あ。", f"あ{char}。")), published=True)))
                # frontmatter の中は、書き方によっては生の文字で残らない
                self.assertIn(f"description({code}", "".join(errors(text(description=quote(f"説{char}明")))))
                self.assertIn(f"sources({code}", "".join(errors(text(sources=HEAD["sources"].replace('"t"', quote(f"t{char}"))))))
                raw = "---\ntype: Evidence\ntitle: t\nx-llm-wiki-kind: command\ngenerated: { at: \"2026-12-22T09:00:00Z\" }\n---\n> x\n" + char
                found = check.check_evidence("wiki/raw/2026/12/22/log-1.md", raw, CONFIG, parse_time(NOW))
                self.assertEqual([(f.level, code in f.message) for f in found], [("ERROR", True)])
                found = check.check_evidence("wiki/raw/2026/12/22/log-1.md", raw, CONFIG, parse_time(NOW), published=True)
                self.assertEqual([(f.level, "本文の 2 行目" in f.message) for f in found], [("WARN", True)])  # 公開済みの根拠は直せない
        for char in ("\t", "👨\u200d👩", "⚠\ufe0f", "葛\U000e0100", "a\u200bb", "\u3000", "é"):  # 絵文字・人名の漢字・文書の写しにある、ふつうの文字
            self.assertEqual(errors(text(BODY.replace("あ。", f"あ{char}。"))), [], ascii(char))

    def test_pages_published_before_a_setting_was_changed_only_warn(self) -> None:
        """設定を変えただけで、直す所の無いページが、見直しの候補を埋めないように。"""
        event = '\n  - { by: "a/b", at: "2026-12-22T09:30:00Z", x-llm-wiki-user: "bob" }'
        settled = text(status="stable", verified=event, stale_after='"2027-06-20T09:30:00Z"', **{"x-llm-wiki-valid-days": "150"})
        for change in ({"min_verifications": 2}, {"valid_days": 90}):
            with self.subTest(change=change), mock.patch.dict(CONFIG, change):
                self.assertEqual(errors(settled, published=True), [])
                self.assertEqual(len(errors(settled)), 1)
        # 設定では説明の付かない食い違いは、公開済みでも誤り
        for wrong in (text(status="stable"), text(**{"x-llm-wiki-valid-days": "0"}), text(**{"x-llm-wiki-valid-days": '"150"'})):
            self.assertEqual(len(errors(wrong, published=True)), 1)

    def test_hostile_pages_are_reported_not_raised(self) -> None:
        for page in (text(**{"x-llm-wiki-valid-days": "99999999999"}), text(generated='{ by: "a/b", at: "9999-12-31T23:59:59Z", x-llm-wiki-user: "a" }'), "---\na: " + "[" * 5000 + "\n---\n", "x" * 200000, text(BODY + "\n" + "`" * 5000)):
            self.assertTrue(errors(page) or "frontmatter" in str(check.check_page("wiki/common/a.md", page, FILES.__contains__, CONFIG, parse_time(NOW))))


class SecretTest(unittest.TestCase):
    def test_finds(self) -> None:
        for line in ("/c/Users/taro/x", "/mnt/c/Users/taro/x", "C:\\Users\\taro", "C:\\\\Users\\\\taro\\\\x", "C:/Users/taro/x", "/home/taro/x", "C--Users-taro-dev", "taro@corp.co.jp",
                     "DB_PASSWORD=hunter2hunter22", "Authorization: Bearer abcdefghijkl1234", "AccountKey=abcd1234abcd1234==", "hf_" + "a1" * 17, "sk_live_" + "a1" * 12, FAKE_KEY,
                     "-----BEGIN PGP PRIVATE KEY BLOCK-----\n\n" + "Ab1c" * 12, '"api_key": "abcd1234efgh5678"', "postgres://u:pass1234@h/db", "ghp_" + "a" * 36):
            with self.subTest(line=line):
                self.assertTrue(check.check_text("x", line))

    def test_finds_names_written_together_and_short_passwords(self) -> None:
        key = "9f8e7d6c5b4a39281706abcd"
        for line in (f'"accessToken": "{key}"', f'"clientSecret": "{key}"', f"refreshToken: {key}", '"dbPassword": "Xk29dkLLq0912mmQ"', f"//registry.npmjs.org/:_authToken={key}",
                     f"SharedAccessKey={key}=", f"SYSTEM_ACCESSTOKEN={key}", f"https://x.blob.core.windows.net/c?sv=1&sig={key}%3D", f"hvs.{key}", "curl -s -u admin:S3cretPassw0rd https://x",
                     "tool --password S3cretPassw0rd", "DB_PASSWORD=Hunter22!", "Password=P@ssw0rd1;", "Server=db;Uid=sa;Pwd=Xk29dkLLq0912mmQ;", "pypi-" + key * 2,
                     f"GOCSPX-{key}", "dop_v1_" + "a1" * 32, f"SG.{key}.{key}", f"sk-proj-{key}"):
            with self.subTest(line=line):
                self.assertTrue(check.check_text("x", line))

    def test_finds_values_in_the_shapes_tools_print(self) -> None:
        value = "S3cretPassw0rd99"
        for line in (f"Password          : {value}", f'<add key="DbPassword" value="{value}" />', f"<password>{value}</password>", "redis://:p4ssw0rdXyz12@redis:6379/0",
                     '{\\"password\\":\\"' + value + '\\"}', '{\\"clientSecret\\":\\"9f8e7d6c5b4a39281706\\"}', "Password=Pa$$w0rd2026;", f'"password" => "{value}"', f'password := "{value}"',
                     f'"password":"{value}","user":"a"', "https://bob:%21Passw0rd99@host/x", "Authorization: Basic dXNlcjpwYXNzd29yZA==", "Authorization: Basic dXNlcjpwYXNz",
                     f"Password:\n{value}", "AZURE_CLIENT_SECRET=Abc8Q~x1y2z3abcdef", "PrivateKey = /Ab3dEfGh1jKlMnOpQrStUvWxYz0123456789abcdef="):
            with self.subTest(line=line):
                self.assertTrue(check.check_text("x", line))

    def test_finds_them_right_next_to_japanese(self) -> None:
        for value in (FAKE_KEY, "ghp_" + "a1" * 18, "npm_" + "Ab1c" * 9, "https://bob:S3cretPassw0rd@host/x", "taro.yamada@corp.com", "taro@corp.co.jp", r"C:\Users\taro\x", "/home/taro/x", "/Users/taro/x"):
            for line in (f"値は{value}を使う", f"値は{value} を使う", f"値は {value}を使う", f"値（{value}）"):
                with self.subTest(line=line):
                    self.assertTrue(check.check_text("x", line))
        for line in ("password:\u3000S3cretPassw0rd99", "password =\u00a0S3cretPassw0rd99", "password：S3cretPassw0rd99", "curl\u3000-u admin:S3cretPassw0rd"):
            with self.subTest(line=line):
                self.assertTrue(check.check_text("x", line))
        for line in (r"C:\Users\さくらこ\proj\x.cpp(12): error", "C:/Users/たろう/x", "/mnt/c/Users/さとう/x", "C:/Users/やまだ1/x", "C:\\\\Users\\\\たろう\\\\x"):
            with self.subTest(line=line):
                self.assertTrue(check.check_text("x", line))
        for line in (r"C:\Users\にある", r"C:\Users\の下に作る", r"C:\Users\の下のAppData\Local\Temp に置かれる", "C:/Users/または/home/ の下", "C:/Users/ではなく/home/に置く", "場所はC:/Users/、名前は自由", r"C:\Users\やC:\ProgramData\を消す", "ファイルは/home/にある", "設定は/home/以下に置く", "API の/Users/を呼ぶ", "場所は/home/runnerにある", "置き場所は/home/、名前は自由"):
            with self.subTest(line=line):
                self.assertEqual(check.check_text("x", line), [])

    def test_finds_more_forms(self) -> None:
        key, word = "Ab1cD2eF3gH4iJ5kL6mN7oP8", "S3cretPassw0rd99"
        for line in ("xapp-1-A0AB12CD3-1234567890123-" + "ab12" * 16, f"dckr_pat_{key}abc", f"glrt-{key[:20]}", "ya29.a0AfB_" + key * 4, f"whsec_{key}", "oy2" + "ab1c" * 10 + "abc",
                     '{"auths":{"ghcr.io":{"auth":"b2N0b2NhdDpTM2NyZXRQYXNzdzByZDk5"}}}', "    client-key-data: LS0tLS1CRUdJTiBSU0E" + key * 4, f"DB_PASS={word}", f"passphrase: {word}",
                     f"パスワード：{word}", "パスワード: admin1234でログイン", "パスワード: 1PasswordX9!z", f"RABBITMQ_DEFAULT_PASS={word}", f"smtp_pass: {word}", f"ansible_become_pass: {word}",
                     f"`--token {key}`を渡す", f"--password {word}を渡す", "https://bob:S3cret*Pass@host/x", f"SECRET_KEY_BASE={key * 3}", f"//reg.x.com/:_auth={key}", f"> vsce publish --token {key}", f"> dotnet nuget push a.nupkg --api-key {key}",
                     "https://hooks.slack.com/services/T0AB12CD3/B0AB12CD3/Ab1cD2eF3gH4", "https://discord.com/api/v10/webhooks/123456789012345678/Ab1cD2eF3gH4", "https://bob:S3cret,Pass(9)@host/x",
                     "password=Hunter2.Summer.Holiday9", "password: correct.horse.battery9", "Password=aB3.dE5.fG7;"):
            with self.subTest(line=line):
                self.assertTrue(check.check_text("x", line))
        for line in ("--- PASS: TestParseUtf8Input2 (0.00s)", "PASS: test-utf8-decode-1.sh", "auth: oauth2-proxy-v7.5", '"auth": "authorization_code1"', "パスワード: 12文字以上で英数字を含む",
                     "パスワード: 1Passwordで管理する", "パスワード：Argon2idでハッシュ化して保存", "パスワード: AES-256-GCMで暗号化して保存", "password: PBKDF2-SHA256 で計算する",
                     "shadow_pass: 0.8132ms", "main_pass: R8G8B8A8_UNORM", "VkRenderPass render_pass = framebuffers[0].render_pass;", "2-pass: 120.55fps", "last_pass=2026-12-22T10:00:00Z",
                     '"auth": "/api/v1/auth/login"', '"auth": "applicationDefault"', '"auth": "src/middleware/auth"', "`foo --token abc1`のように、引数に書くと履歴に残る", "`foo --password abc1`のように書く",
                     "--token <token>", "--token ${TOKEN}", "--api-key %KEY%", "--token-file /run/x1"):
            with self.subTest(line=line):
                self.assertEqual(check.check_text("x", line), [])

    def test_tells_a_password_from_a_result(self) -> None:
        value = "S3cretPassw0rd99"
        for line in (f'const char* wifi_pass = "{value}";', f"keystore_pass: {value}", f"db1_pass={value}", f"key-pass={value}", f"MAIN_PASS={value}", "DB_PASSWORD=bitwarden2024", "password: 1password123",
                     '{"method":"host.get","auth":"' + "0a1b2c3d" * 4 + '","id":1}'):
            with self.subTest(line=line):
                self.assertTrue(check.check_text("x", line))
        for line in ("shadow_pass: 0.8132ms", "z_pass: R8G8B8A8_UNORM", "tests_pass: 120/120passed", "last_pass: 2026-12-22T10:00:00", "パスワード: AES-256-GCMで暗号にする", "password: pbkdf2_sha256 で計算する",
                     '"auth": "applicationDefault"', '"auth": "/api/v1/auth/login"'):
            with self.subTest(line=line):
                self.assertEqual(check.check_text("x", line), [])

    def test_passes_after_the_value_was_replaced(self) -> None:
        """知らせのとおりに直したら、通る。"""
        for line in ("(postgresql://app:***@db.internal:5432/app)", "https://x-access-token:***@github.com/org/repo.git/", "https://user:xxxxx@host",
                     '{"url":"https://hooks.slack.com/services/<伏せ字>","channel":"#dev"}', "https://hooks.slack.com/services/T0AB12CD3/B0AB12CD3/<伏せ字>", "https://hooks.slack.com/services/<伏せ字>へ送ると404が返る",
                     "https://discord.com/api/webhooks/123456789012345678/<伏せ字>", "-----BEGIN RSA PRIVATE KEY-----\n<伏せ字>\n-----END RSA PRIVATE KEY-----\n" + "a1" * 32,
                     "`-----BEGIN RSA PRIVATE KEY-----` と `-----BEGIN PRIVATE KEY-----` の違い"):
            with self.subTest(line=line):
                self.assertEqual(check.check_text("x", line), [])

    def test_leaves_ports_accounts_and_pointers(self) -> None:
        for line in ('{"target":"http://localhost:3000","plugins":["@vitejs/plugin-react"]}', "`http://localhost:3000`は`@nestjs/core`が待ち受ける", "http://localhost:8080にアクセスすると@RequestMappingが",
                     "uses: docker://alpine:3.18@sha256:0123456789abcdef", "/home/jenkins/agent/workspace/foo", "COPY --from=build /home/gradle/src/build/libs/app.jar /app/", "/home/ec2-user/app",
                     "password: /run/secrets/db1_password", "password: op://vault1/item/password", 'DB_PASSWORD="op://vault1/db/password"', "password: 'vault://kv/app1/db'", "db_password = random_password.db1.result", "db_password = module.db1.password"):
            with self.subTest(line=line):
                self.assertEqual(check.check_text("x", line), [])

    def test_leaves_variables_samples_and_expressions(self) -> None:
        for line in ("https://x-access-token:${GITHUB_TOKEN}@github.com/x", "postgresql://postgres:postgres@db:5432/test", "https://{user}:{password}@host/x", "https://oauth2:$GITLAB_TOKEN@gitlab.com/a/b",
                     "https://bob:%PASSWORD%@host/x", "password: SHA256でハッシュにして保存される", "password: required、8文字以上", '{"password":"p1","name":"bob"}', '{"password":"test1","user":"alice","port":80}',
                     "Authorization: Bearer YOUR_ACCESS_TOKEN", "Authorization: Bearer $TOKEN", "Token token = lexer.NextToken(1);", "var token = JToken.Parse(utf8Text1);", "private_key: ~/.ssh/id_ed25519",
                     "private_key: /etc/ssl/private/key1.pem", "items.Where(token => token.Kind1Value == 2)", "public string ApiKey => _options1.ApiKeyValue;", "PasswordLastSet   : 2026/12/22 10:00:00",
                     "token := parser.next1Token()", "<password>${env.PASSWORD1}</password>", "GET /home/index HTTP/1.1"):
            with self.subTest(line=line):
                self.assertEqual(check.check_text("x", line), [])

    def test_finds_home_folders_in_any_spelling(self) -> None:
        for line in (r"\\wsl.localhost\Ubuntu\home\taro\x", r"\\wsl$\Ubuntu\home\taro", r"C:\\\\Users\\\\taro", "/c/users/taro/x", "/mnt/c/users/taro", r"c:\users\taro", "/Users/taro"):
            with self.subTest(line=line):
                self.assertTrue(check.check_text("x", line))

    def test_leaves_ordinary_code_alone(self) -> None:
        for line in ("val ctx = this@MainActivity.applicationContext", "icon@2x.png", "getty@tty1.service", "foo@bar.dll", "npm i foo@1.2.3", "GET /users/me HTTP/1.1", "GET /users/123 HTTP/1.1",
                     "/home/site/wwwroot", "/home/linuxbrew/.linuxbrew/bin/brew", "/home/vsts/work/1/s", r"C:\Users\ContainerAdministrator\AppData", "pk_order_item_allocations_order_id",
                     "sk-learn-something-long-name-here", "api_key=settings.OPENAI_API_KEY_V2", "PublicKeyToken=b77a5c561934e089", "CancellationToken: token1Value", "NextToken: page2abcd",
                     "PWD=/c/work/proj1x", r"pwd: C:\work\app2xyz", "accessToken = await GetToken2Async(x)", "maxTokens: 4096", 'nextPageToken: "CAUQAA"', "password: getPassword2()",
                     "password: ${{ secrets.DB_PASSWORD_2 }}", 'curl -u "$NAME:$PASS2" https://x', "PasswordHash2 = compute()"):
            with self.subTest(line=line):
                self.assertEqual(check.check_text("x", line), [])

    def test_the_check_does_not_slow_down(self) -> None:
        for text in ("a" * 60000, "a_" * 30000, "a.b@" * 15000, "/" * 60000, "password=" * 7000, "curl " * 12000, "- > " * 15000, "token" + " " * 60000, "password=" + "a_" * 30000, "-----BEGIN PRIVATE KEY-----" * 2000, "a_pass" * 10000, "<token>" * 8000, 'key="' * 12000, "a://:" * 12000):
            started = time.perf_counter()
            check.check_text("x", text)
            pages.fence_open(text)
            self.assertLess(time.perf_counter() - started, 5, text[:10])

    def test_leaves_alone(self) -> None:
        for line in ("C:/Users/Public/x", "C:\\Users\\<ユーザー>\\x", "/home/runner/work", "~/home/x", "https://github.com/users/foo", "git@github.com:a/b", "a@example.com", "token: string", "secret = os.environ['X']",
                     "password: <伏せ字>", "max_tokens=100000000000", "noreply@anthropic.com", "1+x@users.noreply.github.com", "/users/:id", "api/home/index.html"):
            with self.subTest(line=line):
                self.assertEqual(check.check_text("x", line), [])

    def test_the_value_itself_is_not_shown(self) -> None:
        found = check.check_text("x", f"a\n{FAKE_KEY}")
        self.assertIn("2 行目", found[0].message)
        self.assertNotIn(FAKE_KEY[4:12], str(found))
        # 書いた本人への返事では、どの行のことかが分かるように、値の手前までを全部挙げる
        found = check.check_text("x", "token = 9f8e7d6c5b4a39281706\na\nDB_PASSWORD: S3cretPassw0rd99", hint=True)
        self.assertEqual([f.message for f in found], ["パスワードや鍵の値らしいものがある(2 か所: `token =…`、`PASSWORD:…`)。値を `<伏せ字>` に置き換える"])

    def test_the_name_of_this_pc_user(self) -> None:
        with mock.patch.object(check, "local_names", return_value=["hanako"]):
            for line in ("D:\\work\\hanako\\x", "hanako@pc", "/srv/Hanako/x", "D:\\work\\hanakoにある", "名前はhanako@pc"):
                self.assertTrue(check.check_local("x", [], line), line)
            self.assertIn("(項目、本文の 2 行目)", check.check_local("x", ["/srv/hanako/x"], "a\n/srv/hanako/x")[0].message)
            self.assertEqual(check.local_names(), ["hanako"])
        with swapped(USERNAME="さくらこ", USER="runner"):
            self.assertIn("さくらこ", check.local_names())
            self.assertNotIn("runner", check.local_names())
        with mock.patch.object(check, "local_names", return_value=["hanako"]):
            for line in ("hanako さん", "yahanako/x", "hanakosan@x"):
                self.assertEqual(check.check_local("x", [line], line), [], line)


class TreeTest(WikiTest):
    def findings(self, **kwargs) -> str:
        with swapped(LLM_WIKI_HOME=str(self.world.dir / "home-tree")):
            repo = Repo(self.world.url)
        repo.ensure_clone()
        return check.render(check.check_tree(Tree(repo, repo.tip()), CONFIG, self.now, **kwargs))

    def test_the_first_contents_are_clean(self) -> None:
        self.assertIn("エラー 0 件 / 警告 0 件", self.findings(with_evidence=True))

    def test_evidence_from_a_file_says_which_file(self) -> None:
        head = 'type: Evidence\ntitle: t\ngenerated: { at: "2026-12-22T09:00:00Z" }\nx-llm-wiki-kind: file\n'
        for more, count in (("", 1), ('x-llm-wiki-from: "foo SDK 3.2 の include/foo.h"\n', 0)):
            self.assertEqual(len(check.errors(check.check_evidence("wiki/raw/2026/12/22/log-1.md", f"---\n{head}{more}---\nx\n", CONFIG, self.now))), count)

    def test_whole_tree_rules(self) -> None:
        raw = {"wiki/raw/2026/12/22/log-1.md": "x", "wiki/raw/bad.md": "x"}
        self.world.seed({**raw, "wiki/common/a.md": text(tags="[builds]"), "wiki/common/b.md": text(), "wiki/common/A.md": text(), "why?.md": "x", "tool.py": "x", "wiki/common/x.txt": "x", "wiki/common/a\n# b.md": "x", "wiki/common/broken.md": "---\na: [\n---\n"})
        got = self.findings(with_evidence=True)
        for expected in ("表示できない文字", "a\\n# b.md", "大文字と小文字だけが違う", "Windows で作れない名前", "README.md と wiki/ だけ", ".md でない", "frontmatter を読めない", "題名が", "表記がゆれている: build(2) / builds(1)", "根拠の置き場所"):
            self.assertIn(expected, got)


if __name__ == "__main__":
    unittest.main()
