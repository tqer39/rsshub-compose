# 開発言語と検証方式の選定

## 要件

RSSHub と Redis を Docker Compose で運用し、XML・キャッシュ・再起動を実コンテナで検証する。
macOS と Linux で同じ入口を使い、個人の収集対象や秘密を保存しない。

## 候補

Python の標準ライブラリ、JavaScript、シェルを比較した。
XML 解析と Docker の状態検査は既存の Python で実装済みであり、移植する利点が少ない。

## 選定理由

Python の検証と JavaScript の固定ルートを保持し、mise-project で既存タスクを共通の入口へ接続する。
Node.js の依存は文書の lint 専用とし、RSSHub 本体は公式の固定イメージを使う。
整形は Ruff、単体テストは unittest、ビルド相当の検査は Python と JavaScript の構文検査とする。
実コンテナの検証は Docker が必要なため独立した verify:ci とし、CI の必須判定に含める。
macOS では OrbStack、Linux の CI では Docker Engine を使う。Windows は検証対象に含めない。
