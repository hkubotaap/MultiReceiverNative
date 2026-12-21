<!-- Copyright (C) 2026 AMBE+2 PC reference codec contributors
SPDX-License-Identifier: GPL-3.0-only
See NOTICE.md for scope and third-party material.
-->

# 出典と配布条件

このプロジェクトは AMBE+2 3600/2450 の調査文書と PC 参照実装です。
出典と取得範囲は [SOURCES.md](SOURCES.md)、未確認事項は
[UNRESOLVED.md](UNRESOLVED.md) に記録しています。

## GPL-3.0-only の適用範囲

このプロジェクトの独自のコード・説明文は **GNU General Public License
version 3 only（SPDX: `GPL-3.0-only`）** で提供します。
ライセンス全文は [LICENSE](LICENSE) に収録しています。
著作権表示は `Copyright (C) 2026 AMBE+2 PC reference codec contributors` とします。

独自の Python/C コード、テスト、ツールには SPDX 識別子を記載します。
第三者由来の数値表を含む仕様書と生成表には、ファイル全体を GPL とする
SPDX 識別子を付けず、適用範囲と出典の確認先を記載します。
GPL の指定は、このプロジェクトが許諾できる独自部分に適用するものです。
第三者資料に対する新たな権利や第三者の特許許諾を与えるものではありません。

LICENSE 末尾の適用例にある「or any later version」はライセンス本文の例文です。
このプロジェクトの許諾は version 3 only であり、その例文を採用したものではありません。
独自部分は GPLv3 の無保証・責任制限条項に従って提供します。

## 規格由来のデータ

[仕様書の附録](AMBE2_DECODER_SPEC.md) の数値表には、
TIA 規格から取得したデータが含まれます。`impl/ambe2/_tables.py` と
`impl/c/ambe2_tables.h` は仕様書から生成した表です。
原資料の転載制限については SOURCES.md §3 の記録を参照してください。
数値表およびそれを含む成果物の配布条件の確認は未完了です。
この未確認の表に対して、GPL の再許諾が完了したとは表示しません。
原本 PDF・全抽出テキスト・ページ画像は公開対象に含めません。

## 比較資料

mbelib / mbelib-neo は第三者の比較資料として記録しています。
実装 README の説明では、そのコード・数値表をこの実装へ取り込んでいません。
比較したローカル版と公開版の違い、取得範囲は SOURCES.md §1.12 に記録しています。
第三者プロジェクトのライセンスを、このプロジェクトのライセンスとして扱いません。

## 非公開の試験データ

実録音と、その復号音声・再符号化データ・解析ログは Git 管理から除外します。
公開文書では対象を `S48` / `DATASET-T98-S48-v1` と呼び、元の保存先、録音日時、
チャンネル、周波数を含むファイル名は記載しません。
技術的な照合に必要なハッシュ、フレーム数、比較結果は保持しています。

独自の実装・仕様整理であることと、公式認証・製品互換性・利用許諾の確認は別です。
既存の未確認事項 U-015 は維持しています。
