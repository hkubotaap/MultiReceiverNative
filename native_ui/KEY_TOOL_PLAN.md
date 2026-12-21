# 記録確認ツール（key_tool.py）のC++移植計画

2026-12-12。ユーザー決定: **全部をC++へ**（使う機能は、一覧・絞り込み・削除、再生・シーク・スペクトログラム、鍵の指定・探索、統計・DQPSK・フレーム解析）。
元: `app/key_tool.py` 9,191行（`KeyTool` 4,300行、`FrameAnatomy` 1,100行、ほか各種ダイアログ）＋ `app/core/*` の約20ファイル。常駐プロセスで約380 MB。

## 方針

- 別プロセスの `recording_tool_native.exe`（ImGui。`multireceiver_native.exe` の `renderer.cpp` などを共有）。コントローラーが今のPython版と同じ手順（`key_tool_instance.json`、`send_show`、`send_open`）で起動と受け渡しをする。
- 部品ごとに、Python版との**差分試験**を先に作る（これまでと同じ進め方）。画面は最後に、部品の上に載せる。
- 既存のCとC++の部品を使う: `recording_scan` / 索引（`index_store.c`、`edu_store_py.c`）、復号（`library_decode.c`、`playback_core.c`、`listening_dsp.c`）、鍵探索（`native_ui/secret/secret_cracker.cpp`）、修復（`audio/recording_repair.cpp`）、ごみ箱（`controller/data_cleanup.cpp` の `shell_recycler`）、`waveOut`（`audio/wave_out.cpp`）、AI雑音除去（`audio/deepfilter.cpp`）。
- 移さないと決めたものが出たら、ここに書く（音質改善 VoiceFixer = PyTorch は、C++では作れない見込み。段階8で決める）。

## 段階

| 段階 | 内容 | 状態 |
|---|---|---|
| 1 | **データ層**。1a ファイル層（列挙、長さ、ヘッダ、付随ファイル、削除）。1b 設定（`key_tool_config.json`）、別名（CSM・ユーザー・メーカー）、鍵の結びつけ（`manual_keys.csv`、`recording_keys.json`）。1c EDUの要約（品質、CRC、ユーザー・メーカー、データ通信の判定）と索引。1d 絞り込み（`_passes_filters`、列の値、日時、レベル）と並べ替え | 1a・1b・1c・1d（絞り込み、並べ替え、列の表示値）済み（2026-12-12）。残り: 録音索引（起動を速くする保存。一覧の窓で必要になったら） |
| 2 | **一覧の窓**（ImGui）。日付選択、列、並べ替え、絞り込み、右クリックの操作、削除、背景読み込み。コントローラーからの起動・表示・選択（`key_tool` / `open_recording`）をC++版に向ける | 2a・2b・2c（別名の編集）済み（2026-12-12）。残り: 絞り込みテンプレート、列の表示の切り替えの保存、起動・表示・選択の受け渡し |
| 3 | **再生**。復号（AMBE+2 / RALCWI / TOKUDER。ライブと同じ核）、聞き取り補正、シーク、スペクトログラム、欠落・CSM切替の表示、スピーカー選択、音量 | 3a・3b・3c（再生、シーク、スペクトログラム、RALCWI）済み（2026-12-12）。TOKUDERの録音は、`key_tool.py` も再生できない（未対応のコーデックとして止まる）ので、移植の対象外（新機能。必要なら、受信時に書かれる `_tokuder_live.wav` を鳴らす）。残り: 聞き取り補正（調整の窓）、音量の追従モード、欠落・CSM切替の表示、スピーカー選択、AI雑音除去（オフライン）、CRC処理の旧モード |
| 4 | **鍵**。鍵の指定と保存、探索（録音内、同じCH＋UC）、候補の試聴、復号し直し、許可ルールの編集、別名の編集 | 未着手 |
| 5 | **解析の窓**。フレームの中身（`FrameAnatomy`）、データ解析、DQPSKのセッション、コーデック比較、RALCWI比較、統計（ダッシュボードのHTMLを書き出して開く） | 未着手 |
| 6 | 設定の書き出し・取り込み、ほかのダイアログ（絞り込みテンプレートなど）、残り | 未着手 |
| 7 | 起動の切り替え: コントローラーを `recording_tool_native.exe` に向け、常駐の `key_tool.py` をやめる | **済み（2026-12-12）**。フレーム解析の窓だけ `key_tool.py --frame-anatomy` のまま（段階5で移す） |
| 8 | 音質改善（VoiceFixer）の扱いを決める | 未決 |

## 1a ファイル層（済み）

`keytool/recording_files.{hpp,cpp}`: `list_files`（日付フォルダと旧フラット配置の列挙、サイズ・更新時刻 ns）、`raw_duration_from_size`、`read_header_info`（freq・CSM・秘話フラグ）、`edu_path`、`recording_files`（rawと同じ交信のedu・rec）、`delete_recordings`（rawを移せなかった交信は、付随ファイルも残す）、`name_date` / `day_folder` / `recording_base`。
試験: `tests/test_keytool_files_native.py`（乱数で作った録音の木8通りで、`key_tool` の同名関数と一致。削除は、使用中の録音を残す動きまで）。
CSMの文字列は、Pythonの `decode("utf-8","ignore")` と `strip()` のうち、不正なバイトの除去とASCII以外の空白は見ていない（実データには無い）。

## 1b 設定・別名・鍵の結びつけ（済み）

`keytool/tables.{hpp,cpp}`: `load_config` / `save_config`（`key_tool_config.json`、`indent=2`、非ASCIIはそのまま）、CSM・ユーザー・メーカーの別名CSV（`load_*` / `save_*`）、`manual_keys.csv` の `load_key_bindings` / `load_manual_keys_full` / `set_key_binding`。鍵の解釈と整形はCの `key_store.c`（`t98_key_parse` / `t98_key_format`）。
読み方は `csv.reader`（`utf-8-sig`、引用符、空行）に、書き方は元のバイト列（見出しの行は LF、CSVの行は CRLF、`manual_keys.csv` と設定はテキストモードで全行 CRLF）に合わせた。
試験: `tests/test_keytool_tables_native.py`（乱数で作ったファイル25＋20通り、設定3通りで、読んだ結果と書いたファイルがPython版と一致）。
見ていないもの: Pythonの `str.strip()` が取るASCII以外の空白、`int()` が読むASCII以外の数字や `1_0` の形。

## 1c EDUの要約（済み）

`keytool/edu_summary.{hpp,cpp}`: `core/analysis/recording_quality.parse_summary` / `gap_values` のC++版（SACCH CRC・RICH parityの受信数、音声枠、ユーザー・メーカーコード、制御が示す秘話・拡張秘話、DJ-DP10の副制御、バーストの欠落）。PythonのJSONと型の規則に合わせた（真偽値は整数と等しい、`type(x) is int` だけが整数、`sacch` / `rich` が空でも辞書でもなければ全体が `None`、UTF-8でなければ `None`）。
試験: `tests/test_keytool_edu_native.py`（乱数で作ったedu 60通り×6本と、実データ `data/edu` の300本で、要約の辞書と欠落値がPython版と一致）。
見ていないもの: PythonのJSONが読む `NaN` / `Infinity`（C++は壊れた行として数える）、64ビットを超える整数。
索引（`recording_index.py`、サイズと更新時刻で要約を覚える）は、一覧の窓（段階2）で必要になったときに足す。

## 1d 絞り込み（済み）と受信レベル

- `keytool/reception_levels.{hpp,cpp}`: `core/analysis/reception_levels` のC++版（利用記録 `monitor/usage_<日>.csv` から、録音の開始時刻と周波数で通話を引き当てて受信レベル dB を返す。日をまたぐ通話、2秒ごとの更新確認）。試験 `tests/test_keytool_levels_native.py`（乱数の記録と名前10通りで、`recording_key` と `level_db` が一致）。
- `keytool/filters.{hpp,cpp}`: 絞り込みの部品。`Value`（Pythonの値: None・bool・int・float・str。`True == 1`）、時間帯（`parse_time_of_day` / `in_time_of_day`、日付をまたぐ帯）、日時の範囲（`parse_dt_key` / `fmt_dt_key`）、受信レベルの条件（`parse_level_filter` / `level_filter_text`）、`deserialize_filters`（壊れた保存値は空に戻す）、`passes_filters`（全条件のAND）、`RecordingFields`（`KeyTool._file_field` のC++版: 日付・周波数・CSM・秘話・音声方式・chグループ・別名・鍵の有無・秘話方式・UC・メーカー）。
  列の値の元: ヘッダ（`read_header_info`）、EDU要約（`parse_summary`）、鍵（`ManualKeys`。CSM → UC → 周波数の順）、帯域表（`controller/bands.cpp` の `load_bands`。`PLAN_BY_FREQUENCY.setdefault` と同じく、最初の帯域のグループ）。
  試験 `tests/test_keytool_filters_native.py`（部品の入力の組み合わせ、10通りの録音の木で全列の値と8通りの絞り込みの結果がPython版と一致。`KeyTool` を `__new__` で作って `_file_field` / `_passes_filters` を直接呼ぶ）。
- 見ていないもの: 絞り込みの保存（`serialize_filters`、テンプレート）、列の表示用の文（`_fval_text` など。別名の編集と一緒に一覧の窓で）、並べ替え、録音索引（`recording_index.py`）。

## 1d 一覧の行・色・並べ替え（済み）

`keytool/list_rows.{hpp,cpp}`: `recording_row`（ファイル名だけで決まる4列）、`RowModel::details`（`KeyTool._row_details`: 名前の色、局（別名つき）、UC（別名つき）、秘話・拡張秘話・RALCWI、CRC、欠落、最長欠落、受信レベル）、`sort_value` と `sort_files`（時刻・ch・周波数・長さ・局・UC・秘話・CRC・レベル・欠落・最長欠落。不明は向きに関係なく末尾、同値は新しい順）、`channel_label`（351MHz登録局のch番号、467・154MHzの免許局）、`frequency_label`、`user_label`、`crc_color`、`level_label`。
試験 `tests/test_keytool_rows_native.py`（10通りの録音の木と、使用記録つきで、行・詳細・並べ替えキー・全列の昇順降順の並び、ラベル10周波数がPython版と一致）。

## 2a 一覧の窓の第1版（済み）

- `keytool/browser.{hpp,cpp}`（`RecordingBrowser`）: 窓のないモデル。作業スレッドが、録音の列挙、日付とCRCの絞り込み、並べ替えをして、まずファイル名だけの行を公開し、続けてヘッダとEDUが要る列（局・UC・秘話・CRC・欠落・最長欠落・受信レベル・名前の色）を埋めていく。新しい要求が来たら、走っている作業は捨てる。削除（ごみ箱。使用中の録音は付随ファイルごと残す）と、情報パネルの文（CRCの要約、ユーザーとメーカー、データ通信の注意）もここ。試験 `tests/test_keytool_browser_native.py`（5通りの問い合わせで行のセルと色がPython版と一致、削除、情報の文）。
- `keytool/recording_tool_main.cpp` → `recording_tool_native.exe`（ImGui）: 日付の選択（初めは今日、無ければ最新の日）、CRCの範囲（不明も表示）、更新、11列の表（見出しのクリックで並べ替え。既定の向きは Python と同じ）、Ctrl／Shift の複数選択、右クリック（削除・フォルダを開く）、Delete キー、削除の確認、下の情報パネル。`--capture <bmp> --frames N` で画面を保存できる（実データ6,230件で確認）。
- まだ無いもの: 絞り込みの画面（列ごとの値の選択、日時・長さ・受信レベルの条件、札）、別名の編集、再生。起動はまだ `key_tool.py`（コントローラーは変えていない）。

## 2b 絞り込みの画面（済み）

- `keytool/filters.{hpp,cpp}` に、札と値の文を足した: `fval_text`（列の値の表示。None・空は「CSMなし」「不明」、日付、周波数、UC、メーカ、秘話の `0`/`1` も `False`/`True` と同じ扱い）、`field_label`、`py_str`（Pythonの `str(v)`）、`filter_conditions`（札の文。解除に使うキーつき）。
- `RecordingBrowser::request_values` / `values`: 表示中の一覧に出る値と件数（絞り込み中の値は0件でも残す）。作業スレッドが、前回の一覧のフィールド値を覚えておく（`KeyTool._column_values` と同じ）。
- 窓: ツールバーの「絞り込み…」で窓を開く。項目（周波数・CSM・UC・メーカ・秘話・秘話方式・chグループ・別名・鍵・音声方式）ごとに値と件数が出て、「これだけ／含む／除く」（`_add_filter` と同じ。同じモードは累積、別のモードは作り直し）。長さ（以上・以下・ちょうど）、受信レベルの範囲、日時の範囲、時間帯。条件は札になって、×で1つずつ解除できる。「絞り込みをすべて解除」。`--demo-filter` で、この窓と数個の条件つきの画面を保存できる。
- 試験: `test_keytool_filters_native.py`（札の文と値の文）、`test_keytool_browser_native.py`（値の一覧と件数）。Pythonで比べたもの以外に、画面の見た目は保存した画像で確認（実データ6,232件、絞り込み後2,204件）。
- まだ無いもの: 絞り込みテンプレート（保存・呼び出し）、列の右クリックメニュー（ImGuiの既定の見出しメニューと衝突するので、窓に集めた）、列の表示の切り替えの保存、別名の編集。

## 2c 別名の編集（済み）

ツールバーの「別名…」から、CSM別名・ユーザコード(UC)別名・メーカ名の編集窓を開く（`CsmAliasEditor` / `UserAliasEditor` / `MakerAliasEditor` と同じ）。一覧、キーと別名の入力、追加／更新、削除。キーの受け付け方も同じ（CSMは空でなければよい。9桁BCDでなければ注記。UCは0〜511、メーカは0〜127）。保存は試験済みの `keytool/tables`（CSVはバイト一致）で、保存したあと一覧を読み直す（局名の表示が変わる）。`--demo-alias` で画面を保存できる。

## 3a 録音の再復号（済み）

`keytool/offline_render.{hpp,cpp}`: `core/audio/offline_render.py` のAMBE+2の経路のC++版。録音（`read_raw`: ヘッダ v01/v02/v03、周波数・CSM・秘話フラグ・コーデック、フレーム）と、EDUの行（`load_edu_rows`）から、フレームごとに受信と同じパケットを作り（CRC・RICHのparity・モード・欠落・軟判定・回復バースト）、回復バーストの門（`flywheel_recovery` がなければ落として、次のバーストの欠落に足す）、欠落フレームの補填（`conceal_missing`、最大12）、Cの再生核（`AmbeCall`、音声サービスと同じ部品）、8→48 kHzの補間（`Upsampler`）を通す。`OfflineRender::next` が約2秒ぶんずつ返す（最初は2フレーム。再生を早く始めるため）。Cの核が引き受けない録音（RALCWI・TOKUDER・不正なメタデータ）は、理由つきで止める（Pythonのような遅い代替経路は持たない）。
試験 `tests/test_keytool_render_native.py`（実データ4本、6通りの設定、鍵0と12345で、8 kHzと48 kHzのPCMが `offline_render.render` と**完全一致**）。

## 3b 再生・シーク・スペクトログラム（済み）

- `keytool/player.{hpp,cpp}`（`Player`）: 復号の作業スレッド（`OfflineRender`、最初は2フレーム、あとは25フレームずつ）と、出力のスレッド（`audio/wave_out`、80 msずつ、音量を掛ける）。復号しながら鳴らすので、長い録音でも待たない。一時停止（その位置から再開）、停止（先頭へ）、シーク（出力を作り直して、新しい位置から）、音量（0〜200%）。位置は、デバイスに渡した量から、デバイスが持つ約0.24秒を引いて出す。終わりまで鳴らしたら「終了」にして、次の再生は先頭から。
- 録音の長さの見積もり（`max_frames`）で時間軸を決め、復号が終わったら本当の長さに引き直す。
- 音量の自動調整は、Python版の固定モード（`_ListeningVolume` の `_native_fixed`）と同じCの部品 `library_postprocess_fixed`（録音のここまで全体の倍率、短いランプ、0.3秒未満は増幅しない）を、復号した48 kHzの断片ごとに通す。追従モード（`ListeningAgc`）は未対応。
- スペクトログラム（`Spectrogram`）: 0〜8 kHz、FFT 1024点（Hann）、1000列×128行、マグマ色。復号した分の列を足していき、復号が終わったら本当の時間軸で描き直す。
- 窓（`recording_tool_native.exe`）: 一覧の下に再生パネル（▶再生／⏸一時停止、■停止、鍵の入力、「この鍵で再生」、音量、時刻、スペクトログラム。クリックでシーク、再生位置の線）。行のダブルクリックかEnterで、その録音を再生（鍵は、手動鍵のCSM → UC → 周波数の順。ヘッダが平文なら0）。Spaceで再生・一時停止。`--demo-play` で、読み込んだだけの画面を保存できる。
- 試験: `tests/test_keytool_player_native.py`（実デバイスを音量0で動かし、復号した長さが `offline_render` と一致、終わりまで鳴ること、一時停止とシークで位置が動くこと）。音そのものの確認は、耳で行う。

## 4a 検証済みの鍵の引き当て（済み、2026-12-12）

秘話の録音が「鍵0（平文）」で鳴っていた（Python版は、登録鍵が無い録音で、検証済みの鍵の記録を引くか、鍵を探索する）。まず記録の引き当てを移した。
- `keytool/key_cache.{hpp,cpp}`（`RecordingKeyCache`）: `recording_keys.json`（version 1／2）の、同じ録音（サイズと更新時刻が同じ）・同じ周波数・同じユーザーコード・同じ解析の文脈（edu の更新時刻、登録鍵の結びつき）のときだけ鍵を返す。識別は `normcase(relpath(abspath(録音), 記録のフォルダ))`。試験 `tests/test_keytool_keys_native.py`（実データの記録から、当たる・周波数違い・UC違い・サイズ違い・文脈なし・文脈違いの組み合わせ1,500件以上で、Python版の `ReferenceRecordingKeyCache` と一致。実際に当たる件数も確認）。
- 窓（`resolve_key`）: ヘッダが平文なら0、登録鍵（CSM→UC→周波数）、鍵が無い、または通常秘話の鍵でメーカが34（強化秘話）のとき、記録を引く。引けない秘話は「鍵が未確定です」と出して、平文として鳴らす。再生パネルに鍵の出どころを出す（登録された鍵／検証済みの鍵／平文）。
- まだ無いもの: 記録に無い秘話の**鍵の探索**（`RecordingSearch`: 録音のFEC検査、model blocks、線形探索→hybrid検証、声らしさの検証、記録への保存）。次はこれ。

## 4b 鍵の自動探索（済み、2026-12-12）

登録鍵も検証済みの記録も無い秘話の録音は、開いたときに鍵を探索する（Python版の `_autoplay_loaded` → `_search`）。部品ごとに、Python版との差分試験を作って移した。
- `keytool/evidence.{hpp,cpp}`（`RecordingEvidence`）: ブロックごとのFEC（`ambe2_fec`。EDUの行に軟判定の符号語があれば、`soft_fec_decode` と同じ判定）、正常な音声バースト（4×49ビット）、連続区間、5バーストのモデル用ブロック、声らしさの検証に使うフレーム、指標。新しいバーストから64ずつ読む。試験 `tests/test_keytool_evidence_native.py`（実データ8本を、読み進めるたびに、区間・ブロック（2/4/8）・検証フレーム・指標がPython版と一致）。
- `keytool/series_search.{hpp,cpp}`（`SeriesSearch`）: 全系列の線形探索（Cの `secret.c`）→ hybridモデル（onnxruntime）の検証。`score`（2ブロック以上）、`score_recording`（短い正常区間は線形の証拠だけ）、`check_recording_key`（登録鍵の確認）、`search_all_series`。試験 `tests/test_keytool_search_native.py`（実データのブロックを、平文のまま、既知の鍵2〜3種で秘話化したものについて、候補・採否・線形探索の中身・登録鍵の確認が一致）。
- `keytool/speech.{hpp,cpp}`: 声らしさ（`speech_likeness`、`verify_candidates`）。候補の鍵で、新しい64フレームを独自AMBE+2（`ambe2_decode`）で復号し、隣り合う有声フレームのピッチ指標の差が3以下の割合を測る（正しい鍵 0.55〜0.71、誤った鍵は最大 0.33）。試験 `tests/test_keytool_speech_native.py`（6本×鍵6通りで値・対の数が一致）。
- `keytool/recording_search.{hpp,cpp}`（`RecordingSearch`）: 登録鍵 → この録音の正常区間（2/4/8ブロック）→ 同じCH＋UCの近い録音（最大8件、2秒まで）の順に探し、鍵は「線形探索＋hybrid」と「選んだ録音の声らしさ0.45以上」の両方を満たしたときだけ採る。理由の文もPython版のまま。試験 `tests/test_keytool_recsearch_native.py`（時計を固定して、実データの秘話録音と補完録音で、鍵・理由・補完録音・候補・指標が一致。登録鍵の経路も）。
- `keytool/key_job.{hpp,cpp}`（`KeyJob`）: 窓の背景作業。モデルの読み込みは1回、補完録音は「同じ周波数（名前）・ヘッダが秘話・UCが同じ」で時刻が近い順（最大200件から並べ、32件まで確認）、確認できた鍵は `recording_keys.json` に記録する（`RecordingKeyCache::remember`: 録音が変わっていたら記録しない。Python版の記録として読み戻せる）。試験 `tests/test_keytool_keyjob_native.py`。
- 窓: 鍵が分からない秘話の録音を開くと、「鍵を探索中…」と進み具合を出し、見つかったら記録して再生する（見つからないときは、理由を出して鳴らさない）。
- Python版との違い: 補完録音の並べ方は、索引に残る前回の解析結果（`analysis`）を使わない（品質の項は全員同じ）。「低スコアでも再生」の選択、候補の一覧からの試聴は、まだ無い。

## 4c 鍵の手動操作（済み）

再生パネルに「鍵を探索」（登録鍵や記録に関わらず、もう一度探索）、「この局に保存」（入力した鍵を、録音のCSM、無ければ周波数に紐づけ。`set_manual_key` と同じ形式）、「鍵の紐づけ…」（`manual_keys.csv` の編集窓: CSM／ユーザコード(UC)／周波数と鍵の追加・更新・削除。`KeyBindingEditor` と同じ入力の確認）。探索の候補は、上位5件を「鍵・一致率・声らしさ（✓は0.45以上で10対以上）」で出し、ダブルクリックでその鍵で試聴する。読み書きは試験済みの `keytool/tables`（バイト一致）。
まだ無いもの: 許可ルールの編集（`PermitRuleEditor`）、「同じCH＋UCで探索」（手動の補完探索）、強制探索（平文判定を無視）、低スコアでも再生。

## 7 起動の切り替え（済み、2026-12-12）

- `keytool/instance_server.{hpp,cpp}`: `core/audio/tool_instance.InstanceServer` のC++版。`127.0.0.1` の空きポートで待ち受け、`key_tool_instance.json`（port、pid、token）を書く。送信側（`send_show`／`send_open`。受信画面と利用監視が使う）は、Python版のまま使える（試験で、Python版の送信側からC++版へ送って確認）。
- 窓: `--background`（隠れて起動し、受信画面のボタンで出る）、`--resident`（×で終了せず隠す。隠すとき再生を止める）、`--parent-pid`（親が終わったら終わる。2秒ごとに確認）、`--open <録音>`（その日だけに絞って、他の条件を外し、選んで再生。`KeyTool.open_recording` と同じ）。隠れていた画面を出すときは、増えた録音を一覧に入れ直す。
- コントローラー（C++とPython版の両方）: `native_ui/bin/recording_tool_native.exe` があれば、常駐の記録確認ツールとして起動する。`STD_T98_KEYTOOL_NATIVE=0` で `key_tool.py` に戻せる。`--frame-anatomy` だけは `key_tool.py`。
- 試験 `tests/test_keytool_instance_native.py`: 背景起動で隠れていること、Python版の `send_show`／`send_open` が通ること、×で隠れても終了しないこと、トークン違いは断ること、親が終わると終了して指示ファイルも消えること。
- 設定の保存（ウィンドウ位置・列の幅など）、絞り込みテンプレート、段階5の解析の窓は、まだ。

## 3c RALCWIの録音の再生（済み、2026-12-12）

`OfflineRender` に、RALCWIの経路を足した（`core/audio/offline_render.render` が、`VoicePlayback._decode_ralcwi` へ流す経路）。ヘッダがRALCWIの録音は、フレームごとにEDUの行から受信と同じパケットを作り（コーデック名はヘッダから補う）、回復バーストの門を通し、音声サービスの `RalcwiCallPlayback`（通話の秘話・データ境界、1〜2ビット訂正と軟判定、無音ゲート、ニューラルボコーダー v6）で復号して、8→48 kHzに補間する。欠落は、RALCWIのデコーダーがパケットの欠落数を自分で扱うので、AMBE+2のような別の補填はしない。ニューラルボコーダー（onnxruntime）は、初回に別スレッドで読み込み、終わるまで待ってから再生を始める（「RALCWI（ニューラルボコーダー）を準備中…」）。RALCWIの録音は、鍵の探索をしない（`resolve_key` がヘッダで見分ける）。秘話のRALCWI（DJ-DP10）は、音声サービスと同じく「秘話未対応」で鳴らさない。
試験 `tests/test_keytool_ralcwi_native.py`（実データのRALCWI 2本で、8 kHzは±1、48 kHzは±4以内でPython版のPyTorch経路と一致。`tests/conftest.py` が実ワーカーを止めるので、この試験は環境変数で明示的に有効にする）。
まだ無いもの: TOKUDERの録音、RALCWIの試験合成（`ralcwi_synth`）と無線機の受信音（`_radio.wav`）の再生、AI強調。

## 3e 音量（自動・追従）（済み、2026-12-12）

再生パネルに「音量自動」「緩やかに追従」のチェック（`key_tool_config.json` の `norm`・`volume_follow` と共有。切り替えるとその場で保存して録音を作り直す）。追従は `keytool/listening_follow.*`（`ListeningAgc` と同じ `listening_dsp_agc`）。`tests/test_keytool_follow_native.py` がチャンクごとにPython版と照合（±1以内）。固定モード（自動のみ）は従来どおり。

## 3f 音量・聞き取り調整の窓（済み、2026-12-12）

「音量・聞き取り調整…」の窓（`listen_tuning_window.py` と同じ項目: AGC 3項目と速さ、固定ゲイン、ノイズ除去、低音・高音カット、明瞭さ、圧縮、初期値に戻す）。値は `key_tool_config.json` の `listen_tuning` に、スライダーを離したときに保存（受信側の設定とは別）。AGCの値は録音の再生成へ（受信側のAGC値は使わない）、トーン処理は音声サービスの `ListenEnhancer`（Python版と照合済み）を、音量モードの後ろ・スピーカーの直前に掛ける。変更すると録音を作り直して再生し直す（Python版は作り直さず掛け直す）。

## 5a 統計（全録音）（済み、2026-12-12）

`keytool/stats.*`（`compute_stats` と `render_dashboard`）。ツールバーの「統計（全録音）」で、背景で集計して（`data/stats_cache.json` はPython版と同じ形式・同じファイル）、`stats_dashboard.html` を書いてブラウザで開く。`tests/test_keytool_stats_native.py` が実データ約16万件で、交信・edu・キャッシュの中身をPython版と照合（5分かかる。受信が録音を足すので、Pythonが見た範囲で比べる）。SDR#版の `rx_log.csv` は読まない（この環境には無い）。ブラウザを開く部分は、ボタンを押しての確認はまだ。

## 5b 利用許可リスト・一覧のメニュー（済み、2026-12-12）

- 利用許可リスト（`PermitRuleEditor`）: ツールバーの「利用許可リスト…」と、一覧の右クリック「この局を利用許可リストに登録…」（CSM・UC・秘話番号（秘話の録音だけ）・ch・秘話を入れた状態で開く）。規則の解析・保存は受信側（コントローラー）の `usage_rules`（`change_rule_file`、Python版と照合済み）をそのまま使うので、ほかで変更した分を失わない。通話回数・最終通話は `monitor/radio_stats.json` を読むだけ。
- 一覧の右クリック: 周波数・CSM・UC・メーカ・秘話の「これだけ表示／含む／含まない」、詳細フィルタ、絞り込み解除。列見出しの右クリック: 列ごとの絞り込み（日付、値と件数、長さ、CRC、受信レベルのしきい値、並べ替え）。ImGui標準の見出しメニューは `ImGuiTableFlags_NoSavedSettings` の表では開かないよう `vendor/imgui/imgui_tables.cpp` を1行改造。
- 画面での操作（右クリック・追加・削除）は、人の手での確認がまだ。

## 5c 条件の保存・フィルタのテンプレート（済み、2026-12-12）

- 一覧の条件（絞り込み、長さ、日時範囲、時間帯、受信レベル、CRCの範囲、並べ替え）と音量は、`key_tool_config.json` にPython版と同じキーで保存し（条件を変えて1秒後。常駐中に強制終了されても残る）、起動時に戻す。日付は戻さず今日から（Python版と同じ）。ウィンドウの位置・大きさ、列の表示は保存しない。
- フィルタのテンプレート: 詳細フィルタの窓の下に、名前・読込・保存・削除。`filter_templates.json` はPython版と同じ形式（filters, dur, time_range, time_of_day, crc, level）。読込はツールバーの日付を動かさない。
- 設定ファイルへの書き込みは、その時点の他のキーを読み直して更新するだけ。

## 5d 一覧のリアルタイム更新（済み、2026-12-12）

1.5秒ごとに、表示中の日のフォルダだけを読み直し（`RecordingBrowser::live`）、新しい録音・大きさか更新時刻が変わった録音（受信中のもの）だけを読み直して、行を静かに差し替える（「読み込み中」の表示は出さない。何も変わらなければ何もしない）。ヘッダ・edu・受信レベルの結果は前回のものを使い回し、変わったファイルの分だけ捨てる（`RecordingFields::forget`、`ReceptionLevels::refresh`）。別名・鍵・条件を変えたときは今までどおり全件を読み直す。値の一覧は更新のたびに取り直す（`Snapshot::version`）。
`tests/test_keytool_browser_native.py::test_a_live_update_gives_the_rows_of_a_fresh_listing`: 録音が増え、1件が置き換わったあとの行が、最初から作り直した一覧と同じ。日付を選んでいないとき（全日表示）は自動更新しない。実際の受信中の動きと遅れは、まだ測っていない。

## 5e 連続再生（済み、2026-12-12）

再生パネルの「連続再生」: 録音が終わると、一覧の並びに関係なく、時間（ファイル名）が次の録音を選んで再生する（向きは「新しい方へ（時間順）」か「古い方へ」）。一番新しい録音まで来たら待ち、次の録音が一覧に現れたら（リアルタイム更新）続けて再生する。再生し直した録音は、また終わりで次へ進む。選択と一覧のスクロールも次の録音へ移る。録音のない（音が出ない）ものは、すぐ次へ進む。実際に聞いての確認は、まだ。

## 8 VoiceFixer の C++ 化（調査、2026-12-13）

結論: できる。モデルはONNXに書き出せ、GPU（DirectML）でも動く。`app/tools/export_voicefixer_onnx.py` が `voicefixer_analysis.onnx`（約280MB）と `voicefixer_vocoder.onnx` を作り、PyTorchと照合する。
- 解析: 雑音入りメル（1,1,T,128）→ 直したメル。UNetが、時間をまとめて64の倍数にそろえる（元のコードは入力の長さを焼き込むので、テンソル演算で書き直した）。PyTorchとの差は相対 1e-5 程度。
- ボコーダー: メル → 波形（44.1 kHz）。ConvTranspose は DirectML が受け付けない（実行時エラー）ため、位相ごとの Conv ＋ 並べ替えに置き換えて書き出す（数値は同じ。PyTorchとの差 約1e-6）。
- 速さ（10秒の音声に相当する1000フレーム）: CPU 解析0.75秒＋ボコーダー3.5秒、GPU（RTX 4070、DirectML）0.08秒＋0.1秒。GPU結果とCPU結果の差は相対 2e-4 以下。
- GPUには onnxruntime-directml（1.24.4まで。この環境の onnxruntime 1.30 はCPU版）の `onnxruntime.dll` と `DirectML.dll` が別に必要。VoiceFixer用に別のフォルダへ置く。
- 残り: STFT（2048・hop 441）・メルフィルタ・メルの正規化・逆の後処理（30秒ごとの分割、最大値の正規化）を C++ で書き、Python版と聞き比べて確かめる。

## 8b VoiceFixer の C++ 化（済み、2026-12-13）

- `native_ui/voicefixer/`: `VoiceFixerEngine`（STFT・解析・ボコーダーの3つのONNX、30秒ごとの分割、エネルギー制限、中央合わせ）と `resample`。モデルは `vocoders/voicefixer/`（`app/tools/export_voicefixer_onnx.py` が作る。gitには入れない）、DirectML版の `onnxruntime.dll`・`DirectML.dll` は `vocoders/voicefixer/dml/`（onnxruntime-directml 1.24.4）。DirectMLが使えなければ同じDLLのCPU、それも駄目なら受信側のonnxruntime（CPU）で動く。
- STFTもONNXにしている（torchlibrosaのfloat32の畳み込み）: 倍精度のFFTだと、空の帯域の極小の値が変わり、`to_log` を通して結果が大きく変わる（エラー比 約50%）。ONNX化後は 相対誤差 1e-3 以下（CPU 約1e-3、GPU約3e-5）。`tests/test_voicefixer_native.py` が、同梱のPythonで `restore_inmem` と比べる。
- 記録確認ツール: 再生パネルの「AI強調」。再生中の音（音量調整の前）を、44.1 kHzへ変換して強調し、`rec\日付\<名前>_enh_<plain|鍵>.wav` へ保存してから再生する（音量・聞き取り調整は掛け直す）。強調中も再生は止まらない。初回はモデルの読み込みに数秒。
- Python版の `~/.cache/voicefixer` のモデルがあれば、書き出し（`python app/tools/export_voicefixer_onnx.py vocoders/voicefixer`）でONNXを作り直せる。

## 8c VoiceFixer の高速化（済み、2026-12-13）

10秒の音声で、強調の1回あたり: 速度改善前 3〜4.5秒 → 約0.9秒（GPU＋CPU）。CPUだけだと約4.2秒。
- 解析ネットワークをGPU（DirectML）に載せると、録音の長さが変わるたびにDirectMLが組み直して1〜3秒かかる（同じ長さなら0.07秒）。録音はそのたびに長さが違うので、解析はCPU（約0.077秒／秒）、ボコーダー（重い方、CPUだと3.1秒）だけをGPUに載せる。表示は「DirectML（GPU）＋CPU」。
- サンプルレート変換（48k⇄44.1k）を、窓つきsincの表引き（線形補間）にした: 0.63秒 → 0.13秒（10秒の音声、往復）。
- スイッチをONにした状態で起動すると、最初の録音の前に、モデルを背景で読み込んでおく。
- `voicefixer_tool` は `"bench": true` で、各段階の時間を出す。

## 8d VoiceFixer の解析もGPUへ（済み、2026-12-13）

解析を、雑音除去のGRU（`voicefixer_denoise.onnx`、どの長さでも）と、UNet（`voicefixer_unet.onnx`、入力は64ステップの倍数）の2つに分けた。GPU（DirectML）が長さごとに組み直して遅れる（1〜3秒）のは、GRUを含む網だった。UNetだけなら、新しい長さでも0.07〜0.14秒で、64の倍数に切り上げるので長さの種類も少ない。結果はPython版と同じ（余分に長く詰めると結果が変わる: 試験で確認済みなので、詰めるのは元と同じ64の倍数まで）。
STFTとGRUはCPU、UNetとボコーダーはGPU。10秒の音声で、強調1回が約0.25秒（最初の1回だけ約0.7秒）。CPUだけだと約3.8秒。Python版との差は、音の大きさ（RMS）の約5e-4。
