# 配布バイナリに対応するソースの再構成記録

作成日：2026-12-22　状態：作業記録（法的な判断・公開宣言ではありません）

この文書は、配布した MultiReceiverNative のバイナリに対応するソースを、どの元から・どの方法で・どこまで再現できたかを、
確認できた事実だけで書き残すものです。再現できていない部分は「未確認」「推定」と明記します。

## 1. 配布バイナリの出どころ（確認した事実）

- 公開日 2026-12-19、配布先 GitHub リポジトリ https://github.com/hkubotaap/MultiReceiverNative/ のリリース `v2026.12.19`（利用者の申告）。バイナリの配布は 2026-12-21 に停止（利用者の申告）。リリース用 ZIP
  `MultiReceiverNative-win64-v2026.12.19.zip`（SHA-256 `2f3e8b4eb1c39db6c3206ff91bab85f92c08a7321b8e9a2b0687ea71566f617f`、2026-12-19 14:34 作成）の中身は、
  ZIP 内の `manifest.json` と全件（91 ファイル）一致し、exe・dll は `D:\MultiReceiverNative` のものと同一でした。
- 配布物は、研究・開発用のマスター（`D:\ai\DCR_Receiver`）の作業ツリーから、2026-12-19 に
  `diagnostics/build_native_release.py` でビルドしたものです（ビルド記録 `diagnostics/native_release_build.log`、
  ビルド対象：controller_native、recording_tool_native、audio_service_native、rfplan_plan、web_receiver_native ほか）。
  同スクリプトは、機能を削った別のソースではなく、マスターの `native_ui/build`（全機能のソース）をビルドします。
- 配布フォルダの全 exe・dll は、マスター内のスナップショット
  `diagnostics/MultiReceiverNative_release_20261219/`（および `native_ui/bin`、`native_ui/build`）のファイルと SHA-256 が一致しました。
- 配布の公開用の組み立て先は `diagnostics/github_MultiReceiverNative`（配布専用リポジトリ。README に「開発用ソースは含みません」と記載）です。
- 配布版の「秘話・RALCWI・追加の AMBE+2 エンジン」は、**モデルファイルを同梱せず、実行時の機能フラグで無効にしていた**もので
  （`app/runtime_features.json`：`default_ambe_only: true`、`ralcwi: false`）、**ソースコードをビルドから除いたものではありません。**
  実際に、配布バイナリ内に次の文字列があることを確認しました（`recording_tool_native.exe`、`audio_service_native.exe`、`controller_native.exe`）：
  鍵探索の画面（「鍵を探索」「鍵の候補」「秘話キーの紐づけ」）、鍵探索の通信（`Search Pending`、`secret_result`）、
  RALCWI ニューラル復号（`ralcwi_ai`、`neural_v6`、`decoder.pt`）、追加エンジン（`koeori`、`ncd_lut`、`neurodec`）。
  これらの機能は配布版では動作しない状態でしたが、コードは入っています。
- 公開時の説明（配布 README の「同梱／非同梱」）と、このコードの実態（コンパイル済みで入っている）には食い違いがあります。

## 2. 対応するソースの特定

- マスターの Git には、ビルド時点（2026-12-19 14:19）の作業ツリーに対応するコミットがありません。
  ビルド時点の HEAD は `e4784eb`（2026-12-13）で、その後の変更はコミットされないまま作業ツリーにあり、
  2026-12-20 06:28 のコミット `b1ddeb5` にまとめて入っています（150 ファイル）。reflog・stash に別のスナップショットはありません。
- `b1ddeb5` には、配布**後**に作った機能（一覧の「種別」列と絞り込み、GPS 検索の日付指定と結果のキャッシュ）も含まれます
  （コミットメッセージ、README の「次回配布版から」、ファイルの更新時刻による）。
- そこで次の方法で再構成しました（いずれも作業用の一時フォルダで実施。マスターのリポジトリと配布フォルダには書き込んでいません）。
  1. `git archive b1ddeb5` を展開し、MSVC（19.51.36257、配布版と同じコンパイラのビルド番号）、Release、Ninja でビルド。
     未追跡の `native_ui/web/web_page.hpp.in` だけをマスターから補いました。
  2. 配布後の機能を手作業で戻しました（差分は `compliance/reconstruction/revert_post_release_changes.patch`、10 ファイル：
     `edu_summary.*`、`list_rows.*`、`browser.*`、`filters.cpp`、`recording_tool_main.cpp`、`anatomy_window.*`）。
     戻した内容は、「種別」列・絞り込みと、GPS 検索の日付指定・キャッシュです。**この戻し方は推定**で、配布時点の元ファイルは存在しないため、
     記録確認ツールの該当箇所が配布時点と一致する保証はありません。
  3. 比較用に `e4784eb` も同じ方法でビルドし、`b1ddeb5` より遠いことを確認しました（サイズが全く合わない）。

## 3. 照合結果（再構成したビルドと配布バイナリの比較）

| バイナリ | サイズ | 内容の差 |
|---|---|---|
| protocol_service | 一致 | 6 バイト（PE のタイムスタンプ類のみ） |
| multireceiver_launcher | 一致 | 6 バイト（同上） |
| web_receiver_native | 一致 | 1,612 バイト（18 か所） |
| rfplan_plan | 一致 | 約 960 バイト |
| radio_bench_native | 一致 | 約 2,400 バイト |
| controller_native | 一致 | 約 2,300 バイト |
| audio_service_native | 一致 | 約 8,600 バイト |
| multireceiver_native | 一致 | 約 21,000 バイト |
| recording_tool_native | 一致 | 約 251,700 バイト（4,389 か所） |

- 戻す前の `b1ddeb5` そのままでは、`recording_tool_native` が +8,192 バイト、`web_receiver_native` が +512 バイト大きく、
  上記の戻しでサイズが一致しました（種別列などが配布後の機能であることと整合）。
- 差がある 7 本（protocol_service、launcher 以外）は、同じコンパイラで同サイズですが関数の中身が数か所違うため、
  **配布時点のソースと完全には一致していません。** 原因は特定できていません（作業ツリーの状態がコミットと異なる可能性など、推定の域です）。
- ハッシュまで一致したものはありません。

### 3 の追記（2026-12-22）：著作権表示を入れた後の再ビルド

再構成ソースの自作ファイルに、冒頭の著作権・由来の表示（13 行前後）を入れて再ビルドし、配布バイナリと比べ直しました
（再構成ソースは `D:\MultiReceiverNative_corresponding_source`。ビルド先のフォルダはスクラッチ領域）。サイズは 9 本すべて一致のままで、内容の差は次のように減りました。

| バイナリ | 差のバイト数（追記前 → 追記後） |
|---|---|
| web_receiver_native | 1,612 → 22 |
| controller_native | 約 2,300 → 366 |
| radio_bench_native | 約 2,400 → 178 |
| rfplan_plan | 約 960 → 2,083 |
| multireceiver_native | 約 21,000 → 6,611 |
| audio_service_native | 約 8,600 → 7,749 |
| recording_tool_native | 約 251,700 → 252,516 |
| protocol_service、multireceiver_launcher | 6 → 6（タイムスタンプのみ） |

- 差の増減は、ソースの内容そのものではなく、**ビルドしたフォルダのパスの違い**（`__FILE__` の文字列長など）が影響している可能性が高いと考えています。ただし、まだ検証していません。
  元のビルドのパス（`D:\ai\DCR_Receiver\native_ui`）と同じ長さのフォルダでビルドして比べれば、パスの影響を分けられます。この確認は未実施です
  （作業用に `C:\ai\DCR_Receiver` を作る操作が、権限の都合で実行できませんでした）。
- したがって、差が小さくなったことを「ソースが近づいた」とは言いません。比較条件（ビルド先のパス）がそろっていない間は、差の大小の解釈は保留します。

### 3 の追記（2026-12-22 その2）：ビルド先のパス長をそろえた比較

元のビルド先 `D:\ai\DCR_Receiver\native_ui` と同じ長さの `C:\ai\DCR_Receiver\native_ui`（ドライブ文字だけが違う）に再構成ソースを置き、元と同じ構成（`native_ui\build`、Release、Ninja、出力先 `native_ui\bin\pending`）でビルドして、配布バイナリと比べました。サイズは 9 本すべて一致し、完全一致（ハッシュ一致）したものはありません。

| バイナリ | 差のバイト数 | 配布版の exe の更新時刻 |
|---|---|---|
| protocol_service | 6（PE のタイムスタンプ類のみ） | 2026-12-05 |
| multireceiver_launcher | 6（同上） | 2026-12-17 23:00 |
| controller_native | 63 | 2026-12-19 14:19 |
| web_receiver_native | 664 | 2026-12-19 14:20 |
| rfplan_plan | 2,083 | 2026-12-19 14:19 |
| radio_bench_native | 2,711 | 2026-12-17 23:08 |
| audio_service_native | 7,111 | 2026-12-19 14:19 |
| multireceiver_native | 24,640 | 2026-12-17 11:42 |
| recording_tool_native | 248,225 | 2026-12-19 14:19 |

- 配布版のバイナリは、**ビルド時刻がそろっていません**（12-05、12-17、12-19）。マスターの作業ツリーは日々変わっているため、古い時刻のバイナリ（例：multireceiver_native は 12-17 11:42）ほど、基準にしたコミット `b1ddeb5`（12-20 の状態）との差が大きく出ると考えられます。バイナリごとに、ビルド時点のソースが異なる可能性があります。
- パスをそろえても差が残るため、前の追記の「パスの違いの影響」は、一部にとどまると考えています。残る差の大半は、ソースの違い（またはビルド設定の違い）と推定しますが、特定できていません。
- `controller_native`（差 63 バイト）と `protocol_service`・`multireceiver_launcher`（タイムスタンプのみ）は、ほぼ同じソースからビルドされていると見てよいです。

### 3 の追記（2026-12-22 その3）：ビルド記録（`.ninja_log`、`.ninja_deps`、`build.ninja`）による、バイナリごとの依存ファイルの状態の推定

方法：マスターの `native_ui/build` に残るビルド記録から、各 exe がコンパイル・リンクに使ったファイル（ソースと、ヘッダーなどの依存ファイル）を取り出しました。
そのうえで、配布版 exe の更新時刻（リリース時のスナップショットの値）より前にしか更新されていないファイルは、**配布時点と今の内容が同じ**とみなしました
（ファイルの更新時刻が手動で変えられていないことが前提です）。さらに、それらが再構成の基準 `b1ddeb5` の内容と同一かを照合しました。

| バイナリ | 依存ファイル数 | 配布後に更新されたファイル（配布時点の内容が不確定） | それ以外（配布時点と同一と判断できる） |
|---|---|---|---|
| audio_service_native | 102 | 1（`audio/wave_out.hpp`：12-20 15:09 に更新） | 101、すべて `b1ddeb5` と同一 |
| recording_tool_native | 135 | 8（種別列・GPS日付指定関連のヘッダー 4、`wave_out.hpp`、`player.hpp`、`audio_export.hpp`、`filters.hpp`） | 127、すべて `b1ddeb5` と同一 |
| web_receiver_native | 75 | 3（`edu_summary.hpp`、`list_rows.hpp`、`filters.hpp`） | 72、すべて `b1ddeb5` と同一 |
| multireceiver_launcher | 1 | 0 | 1、同一 |
| protocol_service | （6 バイト差のみ。上記の比較で十分） | | |
| controller_native、multireceiver_native、radio_bench_native、rfplan_plan | 【未実施】ビルド記録上のターゲット名が一致せず、依存ファイルの抽出ができていません | | |

- 「配布後に更新されたファイル」は、再構成で戻した `keytool` の10ファイルと概ね一致します（戻し方の推定の根拠が裏づけられました）。
  ただし、`wave_out.hpp`、`player.hpp`、`audio_export.hpp` は、マスターの HEAD 側で 12-20 午後に更新されたもので、`b1ddeb5` の内容が配布時点と同じかどうかは未確定です。
- コンパイル／リンクのオプション（`FLAGS`、`DEFINES`、`INCLUDES`、`LINK_FLAGS`）は、元のビルドと再ビルドで同一でした。
  相違は、`recording_tool_native` のリンクライブラリに、配布後の機能追加（WAV/MP3 の書き出し）で足された `mfplat`、`mfreadwrite`、`mfuuid` があるだけでした。
- `controller_native` の差（63 バイト）の大半は、バイナリに埋め込まれた、連携する別の部品の名前に含まれるハッシュ文字列（8 桁）でした。コードの差は 32 バイトです。
- **ソースが同一なのに差が残る例**：`audio_service_native` は、差の大半が 3 つのオブジェクト（`audio_service_main.cpp`、`recording_repair.cpp`、`service_settings.cpp`）に
  集中しています（リンクマップで特定）。この 3 つのソースは、更新時刻が配布前で、`b1ddeb5` とも HEAD とも同一でした。
  また、この 3 つだけが使うファイル（`audio/engine_ids.inc`、`audio/web_pcm.hpp`）も配布前の更新で、`b1ddeb5` と同一です。
  著作権表示の追加（行番号のずれ）の影響でないことは、表示を入れる前のソースでの再ビルドで確認しました（結果は同一）。
  この差の原因は、のちの追記（その6）で、ビルドしたフォルダのパス（ラムダ式の名前のハッシュによる関数の並び）と特定しました。

### 3 の追記（2026-12-22 その4）：公開前の点検による、再構成ソースの変更（配布バイナリとの食い違い）

再構成ソースは、公開前の点検（`PRE_RELEASE_REVIEW.ja.md`）の結果、次の点で **`b1ddeb5` の内容から変更しています**。配布バイナリに対応するソースとして使う場合は、この変更を前提にしてください。

1. **局識別番号（CSM、9 桁）のダミー化**（2026-12-22）：実在の第三者の局のものが混じっていると、利用者が判断したため、実在らしい番号のうち、RALCWI のデータ（利用者自身の送信）に関わる 1 種類を除く 15 種類を、規則的なダミー値に置き換えました（テキストファイル 53 件、
   大小関係と近接した値の差は保持）。対象は、テスト、フィクスチャのメタデータ、コメント、`native_ui/keytool/recording_tool_main.cpp` のデモ用の初期値です。
   - 配布バイナリには、置換前の番号の文字列が一部残っています（`controller_native.exe`、`rfplan_plan.exe`、`web_receiver_native.exe` に 1 種類、`recording_tool_native.exe` に 1 種類。デモ・テスト由来の値）。
     再構成ソースをビルドしたバイナリは、これらの文字列の分だけ、配布バイナリと異なります。
   - 置換の影響は、**コードの動作ではなく、文字列の値だけ**です。置換前後で、同じテストを走らせ、結果に差が出ないことを確認しました（既存の失敗 2 件を除く）。
   - 置換前の番号と、置換後の番号の対応表は、この文書には書いていません（番号そのものを公開物に残さないため）。
2. **各ソースファイルの冒頭に、著作権・ライセンス・由来の表示を追加**（コメントのみ）。コンパイル結果には影響しません（表示を入れる前後で、同じ位置のバイナリの差が変わらないことを確認済み）。
3. 配布版に含まれる機能のコードは、取り除いていません（秘話の鍵探索を含む）。

この変更を含まない、`b1ddeb5` から戻した状態（配布バイナリとの差を測った状態）の差分は、`compliance/reconstruction/revert_post_release_changes.patch`（種別列などを戻した分）に記録しています。
その後の変更（1、2）の差分は、公開時に、リポジトリの履歴（コミット）に残します。

### 3 の追記（2026-12-22 その5）：公開したソースの動作確認（GitHub から新しくクローンして実施）

`https://github.com/hkubotaap/MultiReceiverNative`（コミット `0eb6989`）を、認証なしでクローンし、ゼロからビルドして、起動と復号を確認しました。

| 項目 | 結果 |
|---|---|
| `native_ui` の全ターゲットのビルド（MSVC、CMake、Ninja） | 500 ステップ、エラー 0 |
| `ctest` | 25 件すべて成功 |
| `sdrio.dll`（`build_sdrio.bat`） | ビルド成功。サイズが配布版と一致（155,648 バイト） |
| `rf_backend.exe`（`build_chanbank.bat`） | ビルド成功。サイズが配布版と一致（654,336 バイト） |
| AMBE+2 の DLL（`app/vendor/tools/build_c.py --variant phase`、MinGW gcc） | ビルド成功。サイズが配布版と一致（202,052 バイト）。再生成した `ambe2_tables.h` は、公開したものと同一 |
| `DCR_Receiver_cpp_controller.bat`（ダブルクリック相当） | 18 秒後に、受信画面（`MultiReceiver Native`）、`multireceiver_launcher`、`controller_native`、`recording_tool_native` が応答 |
| `DCR_Receiver_demo.bat`（模擬受信） | 受信画面が応答 |
| 録音の復号（`keytool_render`、マスターの録音 120 件のうち小さいもの） | 平文の通話 75 件は音声になる（RMS 平均約 2,100）。秘話の通話 45 件は、鍵なしのため、ほぼ無音（RMS 約 3） |

- 組み立ての前提（リポジトリに含まれていないもの）：**ビルド済みの exe ・dll**（上記のとおりビルドが必要）、**同梱の `python/` フォルダ**（librtlsdr・libhackrf・FFTW などの実行時 DLL。第三者のもの）、**`config/`**（既定のプロファイル）、
  `rf_backend.exe` のビルドに必要な **FFTW のヘッダー**（`python/Library/include/fftw3.h`）、AMBE+2 の DLL のビルドに必要な **MinGW の gcc**。今回は、配布フォルダ、またはマスターの同梱環境から補いました。
- 公開したソースだけでは、`DCR_Receiver.bat` はそのままでは動きません（exe と `python/` が無いため）。起動時に、`The Python runtime was not found` と表示されます。
- 確認していないこと：SDR（RTL-SDR・HackRF）を接続した実際の受信、音声のスピーカー出力、秘話の鍵ありの再生、長時間の動作。

### 3 の追記（2026-12-22 その6）：差の原因の特定（結論）

**バイナリの差の大半は、ソースの違いではなく、ビルドしたフォルダのパスによるものでした。** 根拠と範囲は次のとおりです。

1. **環境は同じ**：マスターの現在のソースを、今の環境（同じコンパイラ、同じオプション）でコンパイルすると、マスターのビルドフォルダに残る配布時のオブジェクトと、コード部分がバイト単位で一致しました（`audio_service_main`、`recording_repair`、`service_settings` の 3 つで、差 0）。
2. **パスで並びが変わる**：再構成ソースを、別のフォルダでコンパイルすると、**関数の中身はすべて同一**で（4,450 個、2,977 個、3,460 個）、約 20〜30 個の関数（ラムダ式）の**並び順**だけが違いました。マスターと完全に同じ内容のソースを、別のフォルダに置いてコンパイルしても、同じ現象が出ます。
   MSVC は、ラムダ式の内部名に、ソースのパスから計算したハッシュを使い、その順に関数を並べるためです。パスが違うと、並びが変わり、リンク後のバイナリに、関数の位置の違い（数千〜数万バイトの差）が出ます。
3. **全オブジェクトの照合**：配布版の各 exe に使われたオブジェクトのうち、配布版のリンクより前にコンパイルされたもの（マスターのビルドフォルダに残っているもの）について、再構成ソースをコンパイルして、関数の中身を比べました。

| バイナリ | オブジェクト数 | 照合できたもの | 関数の中身が同一 | 照合できないもの |
|---|---|---|---|---|
| controller_native | 74 | 74 | 74 | 0 |
| multireceiver_native | 28 | 28 | 28 | 0 |
| multireceiver_launcher | 2 | 2 | 2 | 0 |
| radio_bench_native | 1 | 1 | 1 | 0 |
| rfplan_plan | 76 | 76 | 76 | 0 |
| web_receiver_native | 82 | 82 | 82 | 0 |
| audio_service_native | 115 | 114 | 114 | 1（`wave_out.cpp`） |
| recording_tool_native | 156 | 145 | 145 | 11（下記） |

- **照合できた 521 個のオブジェクトは、すべて、関数の中身が配布版と同一**でした。したがって、これらのバイナリの差は、ソースの違いではなく、ビルド先のパス（関数の並び）で説明できます。
  （`protocol_service` は、サイズが一致し、差は 6 バイト（タイムスタンプ）だけです。マスターのビルドフォルダのオブジェクトが配布版より新しいため、この方法では照合していません。）
- **照合できないもの**（のちの追記（その7）で、別の方法により確認）：配布後（2026-12-20）に、マスターのビルドフォルダで再コンパイルされ、配布時のオブジェクトが残っていないもの。`audio_service_native` は `wave_out.cpp` の 1 つ、`recording_tool_native` は 11 個
  （`anatomy_window.cpp`、`audio_export.cpp`、`browser.cpp`、`edu_summary.cpp`、`evidence.cpp`、`filters.cpp`、`key_job.cpp`、`list_rows.cpp`、`player.cpp`、`recording_tool_main.cpp`、`wave_out.cpp`）。
  この 12 個（重複を除く）は、再構成ソース（`b1ddeb5` から配布後の機能を戻したもの）が配布時と同じかどうかを、確認できていません。`recording_tool_native` の差の大きさ（約 25 万バイト）も、ここに由来する可能性があります。
- 完全一致（ハッシュ一致）の確認は、元のビルドと同じパス（`D:\ai\DCR_Receiver\native_ui`）でビルドする必要があり、そのパスはマスター自身が使っているため、行っていません。

### 3 の追記（2026-12-22 その7）：照合できなかった 12 個のオブジェクトの確認（関数レベル）

配布後に再コンパイルされ、配布時のオブジェクトが残っていない 12 個（`audio_service_native` の `wave_out.cpp`、`recording_tool_native` の `anatomy_window`、`audio_export`、`browser`、`edu_summary`、`evidence`、`filters`、`key_job`、`list_rows`、`player`、`recording_tool_main`、`wave_out`）を、
別の方法で確認しました。**配布済みのバイナリ（exe）そのものの中に、再構成ソースから作った関数が、そのまま存在するか**を調べる方法です。

- 方法：再構成ソースをコンパイルし、各関数のコードを取り出して、リンク時に書き換わる部分（呼び出し先や、データの参照のアドレス）を除いて、配布版の exe の中を検索しました。
  リンカーは、使われない関数を取り除くため、再構成ソースをビルドしたバイナリ（`recording_tool_native` は種別列などを戻したもの）に残っている関数だけを対象にしました。
- 基準（誤検出がないことの確認）：配布時のオブジェクトと関数の中身が同一と確認できているオブジェクト 16 個（`imgui.cpp`、`status_core.cpp`、`audio_tools.cpp` など）で、同じ検査をしたところ、**10,136 関数のすべてが配布版の exe に存在**しました（見つからない関数 0）。
- 結果：12 個のオブジェクトの **11,498 関数のすべてが、配布版の exe に存在**しました（見つからない関数 0）。再構成した `recording_tool_native` に、配布後に追加した機能（種別列、GPS 検索の日付指定）のコードが残っていれば、配布版にない関数が出るはずですが、出ませんでした。
  また、`recording_tool_native` は、サイズも配布版と一致しています。
- 限界：(1) リンク時に書き換わる部分（呼び出し先、文字列などのデータの参照先）は、比べていません。参照先だけが違う変更は、検出できません。(2) 逆方向（配布版にあって、再構成ソースにない関数）は、検査していません（サイズの一致が、傍証です）。
  (3) 短い関数（約 6 バイト未満の固有部分がないもの）は、検索の対象外です。
- したがって、**再構成ソースは、これら 12 個のオブジェクトについても、配布版と同じコードを生成すると考えられます**（上の限界を除く）。

### 3 の追記（2026-12-22 その8）：最初の公開で不足していたファイルの追加

公開中のリポジトリを点検し、最初のソース公開（`0fd7c1b`）に、次のファイルが入っていないことが分かりました。開発リポジトリの `.gitignore` が、これらを無視する設定だったためです。2026-12-22 に追加しました（`9a95a1c`）。

- `vocoders/tokuder/`：TOKUDER の重み（`tokuder48_causal_v1.tkw`）、構成（`.json`）、上流の `LICENSE`、注記（`NOTICE.md`：学習データの規約、商標）。`compliance/` の文書が参照していたが、リポジトリになかった。
- `diagnostics/*_native_release.py`（5 本）：2026-12-19 のリリースのビルド・パッケージ・検証に使ったスクリプト。
- `app/runtime_features.json`：配布版で、秘話の鍵探索・RALCWI・追加の AMBE+2 エンジンを、実行時に無効にしていた設定（`default_ambe_only: true`、`ralcwi: false`）。
- `.gitignore` は、上の 2 つのフォルダを、公開対象にするよう変更しました。

## 4. この文書の限界・未確認事項

- 配布時点のソースの完全な再現はできていません。上記の差の原因は未特定です。
- この再構成が配布バイナリの対応ソースとして十分かどうかは、私には断定できません。足りない点は、分かった時点でこの文書に追記し、可能な限り埋めていきます。
- 原著作物（std-t98-tools、tokuder-neurodec）の上流 URL・著作権表示・利用した版・改変日の確認は、`STATUS.ja.md` のとおり未了です。
- 配布版の `native_ui/bin` の 4 本（controller_native、multireceiver_native、radio_bench_native、rfplan_plan）は、作業中の誤ったビルドで一度上書きしましたが、
  マスター内の同一ハッシュのファイルで戻し、`manifest.json` のハッシュ全件と一致することを確認しています。

## 5. このフォルダ（D:\MultiReceiverNative）の位置づけ

- このフォルダ（`D:\MultiReceiverNative`）の `native_ui` などのソースは、配布後に**秘話の鍵探索・復号、RALCWI、追加エンジン、Python の実行系を取り除いた別の版**であり、
  上記の配布バイナリに対応するソースではありません（ビルドして動作確認した版です）。
- 配布バイナリに対応するソースとして扱う場合は、「2. 対応するソースの特定」の再構成（`b1ddeb5` 基準＋推定の戻し）を参照してください。
