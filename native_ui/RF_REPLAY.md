# 保存IQのネイティブ再生（2026-12-16）

ネイティブコントローラーのバックエンド引数に `--replay <capture.cf32>` を指定した経路を、
`rfplan_plan.exe` と `rf_backend.exe` で実行します。Python・GNU Radio・SDRデバイスを起動しません。
`--c-frontend --c-chanbank` を使う単一方式の構成が対象です。

## 入力と処理

- 受信アプリが保存した、周波数変換・初段リサンプル後のcomplex float32 IQを対象にします。
  生のSDRサンプルを同じものとして扱いません。設定は録音時の帯域・サンプルレートに合わせます。
- 初段の回転・リサンプルを重ねず、PFB・チャンネルバンク・相関器へ渡します。
- 入力レートはプランの `frontend.input_rate`（初段リサンプル後のレート）です。
- Supervisorは `--radio` の代わりに `--replay <path> --realtime-replay` を渡します。
  ファイルを録音時と同じ速度で読み進め、最後の短いバッチも処理します。
- 複素サンプルが途中で切れたファイル、NaN・無限大を含むIQはエラーにします。
- 停止ファイルによる終了に対応します。再生中の物理SDRの自動利得・自動周波数補正は使いません。
- RFネットワーク入力・RFサーバーモードとの併用は拒否します。

従来のテスト用 `rf_backend.exe --replay … --sample-clock` は維持しています。
こちらは最速処理とサンプル時刻を使い、参照比較のため従来どおり完全なバッチだけ処理します。
本番の `--realtime-replay` と `--sample-clock` は併用できません。

## 検証

- `test_rf_native_replay.py`: 入力段・レート、利得制御、ペーシング、末尾、停止、異常IQ。
- `test_controller_supervisor.py`: プラン生成後にファイル入力が選ばれ、`--radio` を渡さないこと。
- `test_rfplan_plan.py`: 通常受信・ネットワーク・DQPSK等の既存プランとの回帰比較。
- `test_rf_backend_program.py`: 実IQのフレームと状態の参照比較、テスト用無線入力・制御。

検証中のバイナリは `STD_T98_RFPLAN_TEST_EXE` / `STD_T98_RF_BACKEND_TEST_EXE` で指定でき、
動いている受信アプリの実行ファイルを置き換えずに試験できます。

## 残り

ダイバーシティ、dual/weak demod、旧 `--rf-serve` 経路は引き続き未移行です。
Pythonのバックエンドを直接起動する互換・参照経路も残します。
