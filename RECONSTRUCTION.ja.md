# このフォルダについて（配布版に対応するソースの再構成）

作成日：2026-12-22

このフォルダは、2026-12-19 に配布した MultiReceiverNative のバイナリに対応するソースを、開発用リポジトリ（Git）の履歴から再構成したものです。
**配布時点の作業ツリーそのものではありません。** 方法と、完全には一致していない点は、`compliance/SOURCE_PROVENANCE.ja.md` に事実のまま記録しています。

- 基準：コミット `b1ddeb5`（2026-12-20）を `git archive` で展開（ビルド済みの exe・dll・pyd は除外）。
- 戻した変更：配布後に追加した「一覧の種別列と絞り込み」「GPS 検索の日付指定と結果のキャッシュ」を戻しました（`native_ui/keytool/` の 10 ファイル。差分は `compliance/reconstruction/revert_post_release_changes.patch`）。
  この戻し方は推定です。
- 追加：`native_ui/web/web_page.hpp.in`（Git に未追跡のまま開発用ツリーにあったもの）、`licenses/`、`compliance/`。
- 表示：自作のソースファイルの冒頭に、著作権・ライセンス・由来（tokuder-neurodec、std-t98-tools の系統）と改変の表示を入れました
  （`app/vendor`、`native_ui/vendor` の第三者ソースは対象外。元の表示のあるファイルはそのまま）。
  内容は `compliance/NOTICE_AND_MODIFICATIONS.ja.md` を参照。
- 公開前の点検による変更：局識別番号（CSM、9 桁）のうち実在らしい 16 種類を、ダミー値に置き換えています（配布バイナリにはその一部の文字列が残っています）。詳細は `compliance/SOURCE_PROVENANCE.ja.md` と `compliance/PRE_RELEASE_REVIEW.ja.md`。
- 未確認事項：AMBE+2 の復号表（`app/vendor/ambe2`）は TIA 規格の数値表から生成したもので、配布条件の確認が未了です。学習済みの重みの扱いは `vocoders/tokuder/NOTICE.md`、`compliance/NOTICE_AND_MODIFICATIONS.ja.md` を参照。
- 注意：このソースには、配布版に実際に含まれていた機能のコードが、そのまま入っています（秘話の鍵探索、RALCWI、追加の AMBE+2 エンジンなど。
  配布版ではモデル未同梱と実行時の設定で無効でした）。`D:\MultiReceiverNative` のソースは、それらを取り除いた別の版です。

## ビルド

MSVC、CMake、Ninja が必要です。

```
cmake -S native_ui -B <ビルドフォルダ> -G Ninja -DCMAKE_BUILD_TYPE=Release -DT98_RUNTIME_OUTPUT_DIRECTORY=<出力フォルダ>
cmake --build <ビルドフォルダ> --target controller_native recording_tool_native audio_service_native rfplan_plan web_receiver_native multireceiver_launcher multireceiver_native radio_bench_native protocol_service
```

配布時のビルド対象は `app/tools/build_native_ui.py` 周辺と、`diagnostics/build_native_release.py`（このフォルダには含まれません）に基づきます。
