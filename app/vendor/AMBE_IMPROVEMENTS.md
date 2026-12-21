# 独自AMBE+2の配布側改善（2026-10-17）

## 通常再生の軽量化

`ambe2.fast.Decoder.decode_playback()` は従来と同じC復号器・同じPCM16・同じ状態遷移を使います。PCM用バッファをインスタンス内で再利用し、不要なfloat64 PCMのコピーを省き、詳細メタデータをアクセス時に生成します。返すPCMは独立したコピーで、次の復号で書き換わりません。

`decode()` は浮動小数点PCMと詳細メタデータを従来どおり返します。`core/audio/independent_ambe.py` の通常再生は軽量APIを選び、`last_meta` を読んだ場合には遅延生成した完全なメタデータを返します。Python参照版へのフォールバックも保持しています。

参照版の `_ambe2c.dll` は変更していません。変更前のPythonコード、DLL、Cソースとヘッダーは `ambe2_baseline/` に固定保存し、`snapshot.json` にハッシュを記録しています。

1つのDecoderは1つの時系列ストリーム用です。同じインスタンスで並行復号せず、チャンネルごとに別インスタンスを使います。

## 位相再構成＋高域補正版の既定採用

`ambe2.fast.PhaseDecoder()`（`Decoder(phase=True)` と同じ）は別DLL `_ambe2phaseshelf.dll` を読みます。`c/ambe2.c` を `AMBE2_EXPERIMENTAL_PHASE` 付きでビルドしたもので、FEC・パラメータ復元・振幅・無声合成・誤り判定を保持し、有声音の合成位相を変更します。

根拠は [US5701390Aの式7〜9](https://patents.google.com/patent/US5701390A/en)。対数スペクトル包絡、低域の対称延長、高域の傾き0.72、奇数距離1〜19の0.44/mカーネルから位相を生成し、積分したパルス位置に加えます。外部コーデックには依存しません。

利用者の指定により、Multi Receiverのリアルタイム再生、秘話鍵取得後の再生、WAV録音、記録確認ツールの通常再生に位相再構成＋高域補正版を既定採用しました。共通の `IndependentAmbe()` が位相再構成版を選び、高域補正もONにします。チャンネル・再生用途ごとの状態を保持します。反映にはアプリの再起動が必要です。

`STD_T98_AMBE2_BACKEND` が未指定または `phase` の場合は位相再構成C版 → 参照C版 → Python参照版の順で選びます。`c` / `reference` は参照C版（なければPython）、`python` はPython参照版を指定します。低レベルAPIの `ambe2.fast.Decoder()` は従来の参照合成を保持します。音声ビット解析の数式・内部状態の研究表示もPython参照版を使用します。

評価結果とバイナリを追跡できるよう、プロファイルID `HR-EXPERIMENTAL-REGENERATED-PHASE-v1`、ビルドマクロ、メタデータの `synthesis_experimental` は従来の識別値を保持しています。既定採用は正規デコーダとの一致や聴感上の改善の実証を意味しません。比較画面で匿名A/B試聴を続けられます。

## 高域シェルフのマージ

`D:/ai/ambe/impl` の `HR-HIGHBAND-SHELF-v1` を取り込み、参照合成・位相再構成の両方で `shelf=True` を指定できるようにしました。アプリの既定はONです。比較用の低レベルAPI `Decoder()` / `PhaseDecoder()` は補正OFFを保持し、`shelf=True` で補正を選びます。定数のDLL/Python一致検査、詳細APIと軽量APIのメタデータ識別を維持しています。巨大な整数のゲインは `InputInvalid` で拒否し、Decoderのゲインは読み取り専用にしています。

参照DLLは `_ambe2cshelf.dll`、位相DLLは `_ambe2phaseshelf.dll` です。既存の `_ambe2c.dll` / `_ambe2phase.dll` を上書きせず、統合前の位相ソース・ラッパー・DLLも `ambe2_phase_baseline/` にハッシュ付きで保存しました。OFFのPCM・状態・メタデータは元の参照版／位相版と一致します。

Multi Receiverの **音声設定… → 音声・録音 → AMBE高域補正** で保存・変更できます。`IndependentAmbe.set_shelf()` は選択中のデコーダークラスを保ち、予測・位相・ノイズ・フレーム履歴を引き継いだ新インスタンスへ置き換えます。直前の振幅は補間端点として保持し、次の有効な音声モデルから新しい補正を適用します。欠落だけの間は保存済みモデルを繰り返します。受信再開や通話の初期化は不要です。

新規設定と補正項目が未保存の記録確認設定はONを使います。明示的に保存したOFFは保持します。今回確認した配布先の `audio_settings.json` はすでにON、`key_tool_config.json` には補正項目がなかったため、再起動後は両アプリともONになります。

秘話の出力スレッドも最新の設定を参照し、鍵待ち中・通話終了後に残った履歴の再生にも反映します。記録確認ツールには同じライブオプションと、独立した2つの比較候補を追加しました。根拠資料は [HIGH_BAND_SHELF.md](HIGH_BAND_SHELF.md)、実録音と測定値は [統合評価](../../diagnostics/ambe_shelf_merge_20261017/REPORT.md) を参照してください。

## ビルド・評価

配布フォルダから実行します。

```powershell
py -3.12 app/vendor/tools/build_c.py --cc C:/Users/creli/radioconda/Library/mingw-w64/bin/gcc.exe --variant phase
py -3.12 app/tools/evaluate_ambe_improvements.py --output diagnostics/ambe_improvement_new_run
```

`--variant reference` は参照DLL、`all` は両方をビルドします。対象DLLが実行中プロセスにロードされているとWindowsは上書きを拒否します。`phase` だけのビルドでは参照DLLに触れません。ビルド引数・コンパイラ・ソースとDLLのハッシュは `*.build.json` に保存します。

評価ツールは任意のt98rawを位置引数に複数指定でき、`--key 0..32767`、`--loops`、`--repeats` を指定できます。受信ブロックの比較に加え、独自3版は記録済み欠落を反映した時間軸でも比較します。

テストは `tests/test_ambe_playback_optimization.py`、`tests/test_codec_listening.py`、`tests/test_phase_default.py` にあります。正常入力・hard/soft FEC・49bit変換・tone・repeat/mute・missing・拒否時の状態不変、PCM/メタデータの保持、位相数式との一致を確認します。既定採用についてはMulti Receiverと同じクラスで通常・軟判定・秘話の実復号を行い、位相版とのPCM一致、WAV保存、オフライン再生、チャンネル間の状態分離、欠落補間、鍵取得後のスピーカー再生を確認します。

## 元の開発ツリーとの関係

この変更は配布側 `app/vendor` とアプリに実装しています。元の `D:/ai/ambe/impl` は変更していません。元ツリーの `tools/sync_to_app.py` は配布側のPython/Cソースを上書きするため、今後同期するときは本変更を元ツリーへ取り込んでから実行してください。保存した `ambe2_baseline` は比較の原版として保持してください。

元の開発ツリーへ持ち戻すためのライブラリ側差分を `ambe_improvement.patch` に保存しています。アプリ側の通常再生アダプター・比較画面・テストは配布側のファイルを参照してください。

パッチは高域シェルフ追加後の元ツリーを基準に再生成しました。新しい同期スクリプトは位相版・軽量APIが揃っているかを事前検査し、両DLLとビルド記録・Cソースを同期します。再ビルド判定はC本体だけの更新時刻ではなく、ヘッダー・テーブルも含めたハッシュを使います。
