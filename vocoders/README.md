> **このリポジトリの `vocoders/` について（2026-12-22）**
> 含まれるのは `tokuder/`（TOKUDER〈STD-T99〉の重み `tokuder48_causal_v1.tkw`、構成 `tokuder48_causal_v1.json`、上流の `LICENSE`、注記 `NOTICE.md`）だけです。
> 以下の説明にある `ambe_ai/`、`ralcwi_ai/` のモデル・推論コードと、`voicefixer/` のモデルは、配布版にも、このリポジトリにも含まれません（配布版では、これらの機能のコードはバイナリに入っていましたが、モデルがないため動作しませんでした）。
> 重みの学習データの扱い（JVS・JSUTの規約）と、「TOKUDER」の商標についての上流の注記は、`tokuder/NOTICE.md` にあります。

# ボコーダの共通配置

開発版・配布版とも、このフォルダ内の `ambe_ai/` と `ralcwi_ai/` を優先して使います。
モデル、推論コード、C版DLL、ライセンス表示をまとめた実行用スナップショットです。
学習録音、受信データ、開発用の絶対パスを含む `runtime.json` は収集しません。

`Update_Distribution.bat` を本プロジェクトで実行すると、外部の開発元から採用モデルを
再収集し、アプリ・モデル・同梱Python・最新の画面を配布先へ差分コピーします。
既定の配布先は `D:\STD-T98_grport_win` です。`--destination` で変更できます。
事前確認は `Update_Distribution.bat --plan`、配布後の検証は
`python/python.exe -B app/tools/publish_distribution.py --verify` です。

モデル一覧は補助解析の登録済みワーカーモジュールから収集します。
新しいワーカーモジュールには `PACKAGE_NAME` と `bundle_files()` を宣言してください。
未宣言のまま配布するとエラーにして、モデルの入れ忘れを防ぎます。
`manifest.json` は各推論ファイルのSHA-256を、配布先の
`distribution_manifest.json` はコード・実行環境を含む配布ファイルのSHA-256を記録します。
設定・受信データ・録音は更新対象に含めません。

環境変数 `AMBE_AI_ROOT` / `RALCWI_AI_ROOT` は明示的な開発用指定として引き続き使えます。
通常の配布先はこれらの設定なしで動きます。CPU実行には同梱Pythonを使用し、
AMBEのGPU対応方式は利用可能なCUDA PythonがあればGPUを優先します。
CUDAがない環境でも、同じ採用モデルのCPU経路を利用できます。
