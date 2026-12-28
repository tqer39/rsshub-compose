# RSSHub をローカルで使う

RSSHub と Redis を専用の Docker Compose プロジェクト `rsshub-local` で動かします。
利用 URL は <http://127.0.0.1:1200> です。

## 前提と起動

Docker Compose、Python 3、mise が必要です。Node.js・Go・lefthook・Ruff・actionlint は mise、文書検査ツールは npm の lockfile で版を指定しています。
Mac では OrbStack を起動して `docker context show` が `orbstack` であることを確認してください。
1200 番ポートと同名の Compose プロジェクトをほかで使っていないことも確認します。

```sh
mise trust
mise run bootstrap
mise run check
mise run up
mise run status
mise run verify
mise run verify-restart
```

`verify-restart` はこのプロジェクトの 2 コンテナだけを再起動します。
OrbStack や Mac 全体の再起動は行いません。
停止は `mise run down`、ログ確認は `mise run logs` です。
通常の停止では Redis のボリュームを保持します。
キャッシュを削除する場合だけ `docker compose down --volumes` を実行してください。

## 構成と公開範囲

- RSSHub は `2026-12-18`、Redis は `8.4.0-alpine` を digest まで固定しています。両方の公式イメージに linux/arm64 が含まれます。
- ホストへの公開は `127.0.0.1:1200` のみです。Redis のホストポートは公開しません。
- Redis キャッシュは 300 秒、記事内容のキャッシュは 3600 秒です。Redis は AOF と専用ボリュームで保持し、256 MB を超えるキャッシュは削除対象になります。
- 両サービスは `unless-stopped` です。明示的に停止したコンテナは、自動で再起動されません。
- Chromium は含めません。ブラウザーが必要なルートは追加構成が必要です。
- 定期収集・定期実行・外部の有料 API は設定していません。取得先の制限や変更により個別ルートが失敗する場合があります。

OrbStack はコンテナの IP と `*.orb.local` からの直接アクセス機能も持ちます。
この Compose のポート制限はホスト公開ポートの制限です。同じ Mac や Docker ネットワーク上のプロセスに対するアクセス制御ではありません。
OrbStack 全体のネットワーク設定は既存サービスに影響するため変更しません。
LAN からの接続はこの Mac のネットワークアドレスでも拒否されることを別途確認してください。

## 検証内容

`mise run lint` は Compose の構文と安全条件、Python の回帰テスト、CI 固定入力の JavaScript 構文、Markdown を検証します。
`mise run verify` は稼働中コンテナの health、再起動ポリシー、実ポート設定を検査します。
公開サンプル `/github/issue/DIYgod/RSSHub` を 2 回取得し、XML、記事のタイトル・リンク・本文、応答一致、Redis ヒット増加、対応キーの TTL を確認します。
計測前にこの公開サンプルのキャッシュキーだけを削除し、自然な期限切れとの競合を避けます。
対応キーの TTL が 2 回目に更新されず減少し、RSSHub が `RSSHub-Cache-Status: HIT` を返すことも確認します。
`mise run verify-restart` は再起動後、キャッシュを削除せず最初のリクエストから HIT になることを検査します。
公開フィードに依存するため、外部ネットワーク障害や GitHub の匿名 API 制限では失敗します。
応答本文・キャッシュ値・個人の収集対象はファイルへ保存しません。

CI は `compose.ci.yaml` を重ね、公式の `USER_ROUTES_PATH` で検証専用の記事を実 RSSHub に読み込ませます。
GitHub API の匿名アクセス制限など、外部サービスの状態を CI の合否条件に含めません。
RSSHub による XML と記事の生成、Redis キャッシュ、再起動後のキャッシュ保持は CI でも検証します。
固定入力は `tests/fixtures/routes/ci-fixture.mjs` にあり、ハンドラーが再実行されると本文が変わるため、キャッシュが無効なら検証が失敗します。
通常起動ではこのルートを読み込まず、Mac の `verify` と `verify-restart` は引き続き実際の公開フィードを使います。
HTTP エラー時はステータスと rate-limit 表記の有無だけを報告し、応答本文・任意のヘッダー・URL を診断に出しません。
検証段階を逐次表示し、CI の失敗時は撤去前に `--diagnose` でサービスの状態・health・終了コード・OOM・再起動回数だけを出します。
環境変数・ラベル・healthcheck の生ログは診断に含めません。
検証スクリプトが起動する Docker 子プロセスの stderr も捕捉し、生出力を表示せずにコマンドの失敗を判定します。

```sh
mise run verify:ci
```

`verify:ci` は専用プロジェクト `rsshub-ci` を 127.0.0.1:1201 で起動し、再起動まで検証してボリュームごと撤去します。
同名の検証コンテナ・ボリューム・ネットワークが既にある場合は中止します。通常構成やほかのサービスを停止しません。
通常構成の公開ポートを変える場合も、`RSSHUB_PORT` に設定すれば検証が同じポートを使います。

## 開発標準

[dev-standards v0.4.58](https://github.com/tqer39/dev-standards/releases/tag/v0.4.58) を
公式の `adopt --profile mise-project` と `plan`・`apply` で導入しています。
採用版と生成物は `.standards/lock.json` と `.standards/state.json` で照合します。
生成物は直接編集せず、タスクと道具の正本 `.standards/mise.project.toml` を変更して再生成します。
言語と検証範囲の判断は [選定記録](docs/decisions/0001-language.md) に記録しています。

```sh
mise run bootstrap
mise run check
mise run standards:verify
mise run security:actions
mise run security:secrets
mise run verify:ci
mise run standards:plan -- --output .standards/plans/change.json
# 計画を確認してから反映する。
mise exec -- dev-standards apply --plan .standards/plans/change.json
```

計画に差分がある場合の終了コード 1 は正常です。内容を確認して `apply` へ進みます。

`bootstrap` は固定した依存と lefthook を導入します。既存フックを強制上書きしません。
`check` は設定の整合性、lint、整形、単体テスト、構文検査を行います。
lefthook でも同じ lint と整形検査を実行します。文書は markdownlint・textlint・cspell で検査し、読みやすさを推敲します。
依存の取得元は npm 公式に限定し、インストールスクリプトを無効にして、公開直後の版を避けます。
`package.json` の overrides は文書ツールの推移的依存にある既知の脆弱性を修正するための指定です。
CI の必須チェック `workflow-result` は標準検査と実 RSSHub・Redis・再起動検証の成功を必要とします。
保護ルールは変更しません。自動マージやホストの自律保守への登録はこの導入では行いません。

## X（旧 Twitter）

現行のユーザー用ルートは `/twitter/user/:id/:routeParams?` です。
固定版の実装では、認証なしのときは X が未ログイン利用者に公開するプロフィールページから最新の通常投稿を読みます。
取得できるのは約 5 件と固定投稿で、返信・リポスト・完全な履歴を保証しません。
X の公開ページ取得に失敗した場合、認証なしで使える代替経路はありません。
2026 年 12 月 19 日の実機検証では、公式サンプル `/twitter/user/_RSSHub` は公開投稿を読み取れず HTTP 503 でした。
この環境で X のフィード取得が成功することは確認できていません。

`includeReplies`、明示的な `includeRts`、`count` は認証情報が必要です。
検索・リスト・ホームなども認証付き API が必要です。
公式設定には開発者 API のキーや第三者 API の設定もありますが、この構成には追加していません。
有料 API の契約も行いません。

### X の認証付きで起動する

非公式な自動取得なので、X のアカウントが凍結される可能性があります。取得は必要な分だけにしてください。
値の準備は `tqer39/secrets-ops` の `docs/local-secrets.md` に従います。1Password CLI の `op` も必要です。

```sh
mise run up:x
mise run verify:x
```

`up:x` は、この Mac のキーチェーン `rsshub-op` にある読み取り専用サービスアカウントで 1Password を読みます。
読むのは `op://rsshub-secrets/TWITTER_AUTH_TOKEN/credential` だけです。
値は子プロセスの環境変数だけで渡し、画面・コマンド引数・リポジトリのファイルには出しません。
値を更新したときは `mise run down` の後に `up:x` を実行し直します。
続けて `up:x` だけを実行すると、以前の値で取得したキャッシュ（300 秒）が残り、`verify:x` が新しい値を使わずに成功する可能性があります。

`verify:x` は公開アカウント `NASA` を 1 回だけ取得し、件数と最新投稿の日時だけを表示します。
`count` を付けた認証必須のルートを使うため、成功すれば認証情報が使われています。
失敗しても再試行しません。401・403 やアカウントの制限を示すエラーが出たら、繰り返さず X の画面で状態を確認してください。

認証付き起動には次の違いがあります。

- RSSHub は認証トークンを Redis のキー名に使います。ディスクに残さないよう、Redis の永続化を切り、データをメモリ上に置きます。
- OrbStack では、別ネットワークのコンテナからも IP やドメインで Redis に届きます。キー名を読まれないよう、Redis の TCP はコンテナ内の `127.0.0.1` に限り、RSSHub とは Unix ソケットでつなぎます。
- 起動に失敗するか中断すると、トークンを持つコンテナを残さないよう、両方のコンテナを撤去します。通常構成に戻すには `mise run up` を実行します。
- 再起動するとキャッシュが消えるため、`verify-restart` は通常起動で使います。
- `mise run up` を実行すると、認証なしの通常構成に戻ります。
- 自動再起動のため、Docker はコンテナの設定に環境変数を保持します。`mise run down` でコンテナごと消えます。
- `docker inspect`、コンテナ内の `env`、Redis のキー一覧には値が出るため、実行結果を表示・共有しないでください。

利用者が 1 人の Mac で `127.0.0.1` にだけ公開する前提なので、`ACCESS_KEY` は設定していません。
同じ Mac のプロセスやコンテナは、認証付きの取得を実行できます。共用する場合は先に `ACCESS_KEY` を設定してください。

## 秘密と個人設定

`.env*`、`compose.override.*`、`*.local.*`、`secrets/`、`artifacts/` は Git 対象外です。
この構成は `.env` の秘密を RSSHub に自動で渡しません。
秘密が必要な取得先は、X と同じく実行時だけ 1Password から渡します。
X 以外の認証付きの取得先を追加する場合は、先に RSSHub の `ACCESS_KEY` を設定するなど、同じ Mac の利用者を含めたアクセス制御を設計してください。
設定値を含む `docker compose config` や `docker inspect` の出力を公開しないでください。
購読先一覧、個人設定、取得フィード、キャッシュをコミットしないでください。

## 一次情報

- [RSSHub の公式 Compose](https://github.com/DIYgod/RSSHub/blob/47d01fa094f05a83ba4635a409c196b0e12f98b9/docker-compose.yml)
- [RSSHub のデプロイ資料](https://github.com/RSSNext/rsshub-docs/blob/main/src/deploy/index.md)
- [RSSHub の設定資料](https://github.com/RSSNext/rsshub-docs/blob/main/src/deploy/config.md)
- [固定版 X ユーザールート](https://github.com/DIYgod/RSSHub/blob/47d01fa094f05a83ba4635a409c196b0e12f98b9/lib/routes/twitter/user.ts)
- [固定版 X API の選択](https://github.com/DIYgod/RSSHub/blob/47d01fa094f05a83ba4635a409c196b0e12f98b9/lib/routes/twitter/api/index.ts)
- [固定版 X 未ログイン API](https://github.com/DIYgod/RSSHub/blob/47d01fa094f05a83ba4635a409c196b0e12f98b9/lib/routes/twitter/api/logged-out-api/api.ts)
- [Docker Compose のサービス設定](https://docs.docker.com/reference/compose-file/services/)
- [OrbStack のネットワーク](https://docs.orbstack.dev/docker/network)
- [OrbStack のコンテナドメイン](https://docs.orbstack.dev/docker/domains)
