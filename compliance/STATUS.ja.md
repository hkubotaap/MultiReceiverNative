# ソース提供準備の確認記録

確認日：2026-12-22（前回：2026-12-21）　状態：作業中。対応ソースの再構成と原著作物の表示は進めたが、完了ではない。インターネットへの公開は実施していない。

## 前回（2026-12-21）の記録から訂正する事項

- 前回は「配布版に秘話解読機能は実装されていない」という本人の説明を、そのまま記録していた。バイナリの確認の結果、これは**事実と合わなかった**：
  配布版の `recording_tool_native.exe`、`audio_service_native.exe`、`controller_native.exe` には、秘話の鍵探索の画面・通信、RALCWI ニューラル復号、追加の AMBE+2 エンジンの
  コードがコンパイルされて入っている（モデル未同梱と実行時の設定で無効にしていた）。詳細は `SOURCE_PROVENANCE.ja.md` の 1 節。
- 前回は「`D:\MultiReceiverNative` に開発ソースは見つからなかった」と記録した。現在、このフォルダには、秘話の鍵探索・復号、RALCWI、追加エンジン、Python 実行系を取り除いた別の版のソースがある
  （配布バイナリに対応するソースではない）。配布版に対応するソースの再構成は `D:\MultiReceiverNative_corresponding_source` にある。

## 確認した事実

- 公開日：2026-12-19（利用者の申告）。配布先：GitHub リポジトリ https://github.com/hkubotaap/MultiReceiverNative/ （リリース：https://github.com/hkubotaap/MultiReceiverNative/releases/tag/v2026.12.19 ）。
  公開用の組み立て先リポジトリ（開発側の `diagnostics/github_MultiReceiverNative`）の初回コミットは 2026-12-19 14:35、リリース用 ZIP は同日 14:34 の作成
  （`MultiReceiverNative-win64-v2026.12.19.zip`、SHA-256 `2f3e8b4eb1c39db6c3206ff91bab85f92c08a7321b8e9a2b0687ea71566f617f`。同梱の `SHA256SUMS` と一致）。
  ZIP の中身（91 ファイル）は、ZIP 内の `manifest.json` の SHA-256 と全件一致し、exe・dll は `D:\MultiReceiverNative` のファイルと同一。
  `D:\MultiReceiverNative` のフォルダは、ZIP と比べて `README.txt`（919→1,000 バイト）と `DCR_Replay.bat`（ZIP になし）が異なり、後の状態のもの。
  ※ 配布先ページの現在の内容は、私は確認していない（取得・閲覧はしていない）。
- 配布物は、開発用の `D:\ai\DCR_Receiver` の作業ツリーから、2026-12-19 前後にビルドしたもの。配布フォルダの exe・dll の全件が、開発側のリリース用スナップショットと SHA-256 で一致した。
- 配布版 exe のビルド時刻は一様でない（12-05、12-17、12-19）。対応する単一のコミットはない（`SOURCE_PROVENANCE.ja.md` の 2 節）。
- 再構成ソース（コミット `b1ddeb5` を基準に、配布後の機能を戻したもの）をビルドすると、全 9 バイナリで、配布版とサイズが一致した。内容は完全には一致せず、差は 6 バイト〜約 25 万バイト。
  `protocol_service` と `multireceiver_launcher` は、PE ヘッダーのタイムスタンプだけの差。`controller_native` は 63 バイト（大半は埋め込まれた部品名のハッシュ）。
- コンパイル／リンクのオプションは、配布時と再ビルドで同一。`audio_service_native` の依存ファイル 102 件のうち 101 件は、配布時点と同一と判断できる（ビルド記録による）。
  それでも同バイナリに約 7,000 バイトの差が残り、原因は未特定。
- 原著作物：
  - tokuder-neurodec（https://github.com/tallcat4/tokuder-neurodec 、GPL-3.0-or-later）：コミット `fcd92e9`（2026-10-31）を利用。ファイル別の改変点を記録済み。
  - std-t98-tools（https://github.com/tallcat4/std-t98-tools 、GPL-3.0）：2026-09-14 時点（HEAD `4d2ab5e`。通知が挙げた `c359d84`、`c8e9a2b` を含む）を利用。
    `licenses/application-GPL-3.txt` は上流の `LICENSE` とバイト単位で一致。通知の「`stack_supervisor.py` の 7 行」は、上流の `IMPORT_CHECK_CODE` が C++ の `stack_specs.cpp` に
    移されたものと確認。ファイル単位の対応表は `std-t98-tools_correspondence.tsv`。
- 各ソースファイルの冒頭に、著作権・ライセンス・由来・改変の表示を入れた（再構成ソース 1,152 件、本フォルダ 943 件。第三者のソースと、元の表示があるファイルは対象外）。
- 配布フォルダの `licenses/` と配布 README は変更していない（配布版は元のまま）。
- GitHub 上の配布の状況（2026-12-22 に、利用者のアカウントで読み取りのみ確認。何も変更していない）：
  - リポジトリ `hkubotaap/MultiReceiverNative` は現在 **非公開（PRIVATE）**。作成は 2026-12-19 14:35（JST）、最終更新は 2026-12-21 09:35（JST、可視性の変更とみられるが断定はしない）、
    最後の push は 2026-12-20 13:47（JST）。ライセンス欄は未設定。フォーク 0、スター 0。
  - リリース `v2026.12.19`：2026-12-19 14:35（JST）に公開。ZIP のダウンロード数 45、チェックサムファイル 14（確認時点）。ZIP のサイズ・日時は手元のものと一致。
  - 直近 14 日の閲覧 408 回（ユニーク 195）、クローン 69 回（ユニーク 44）。自分自身の操作を含む可能性がある。
  - 公開されていた説明：リポジトリの説明文「…default AMBE+2 only, no RALCWI vocoder or development sources」、README「Windows x64向けの配布専用リポジトリです。開発用ソースは含みません。」、
    リリース本文「ソースなし配布版」「RALCWIボコーダー・追加AMBE+2エンジン・Python本体・AI音声強調モデルは非同梱」。これらは、バイナリの実態（該当機能のコードが入っていた）と合っていなかった。
  - バイナリ配布の停止の方法：リポジトリの非公開化（利用者の説明と、上記の確認が一致）。

## 未確定の事項

1. 通知受領日。配布先ページの現在の状態（私は確認していない）。
   （配布期間は、公開日 2026-12-19 から、バイナリ配布の停止日 2026-12-21 まで。停止の方法はリポジトリの非公開化。）
2. 再構成ソースと配布時点のソースの差の原因（`audio_service_native` の 3 つのオブジェクト、`recording_tool_native` ほか）。`controller_native`、`multireceiver_native`、`radio_bench_native`、`rfplan_plan` の
   依存ファイルの状態の推定は未実施。
3. 上流 2 件の著作権表示（ファイル単位）の確認。著作権者名「MultiReceiverNative authors」の確定。
4. 同梱した第三者ライブラリの版、適用ライセンス、必要なソース提供等の履行状況。
5. 公開先と、第三者が対応ソースを取得できることの確認。
6. 公開前の点検（`PRE_RELEASE_REVIEW.ja.md`）：局識別の置換（RALCWI データに関わる 1 種類は残す）、RALCWI データ・`demo.t98ui` の扱い（残す）、第三者のモデル・規格由来の表（B。重みは上流と同じ立場で残す、AMBE+2 の表は未確認と明記して公開）は決定済み。秘話関連ファイルの公開範囲（C）は、そのまま全部公開すると決定済み。点検に関する判断事項は、これで完了。

## 参照する条文

GPLv3 第 1 条は、対応ソースに生成・インストール・実行・改変に必要なソースや制御用スクリプトを含めている。第 4・5 条には著作権表示の保持、改変した旨と関連日付の表示等がある。
第 6 条（d）は、ネットで配布する場合の対応ソースへのアクセスについて規定している。第 8 条の 30 日以内の是正による回復には条件がある。通知受領日を確認し、期限内に対応できる事項を一つずつ履行していく。

参照：GPLv3 本文（Open Source Initiative 掲載） https://opensource.org/license/gpl-3.0

## この作業での取扱い

配布バイナリ、配布 README、manifest は変更していない（作業中に誤って上書きした 4 本は、開発側の同一ハッシュのファイルで戻し、manifest と全件一致を確認済み）。
追加した公開説明文は草案であり、外部送信・公開はしていない。
