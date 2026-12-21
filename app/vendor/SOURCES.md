<!-- Copyright (C) 2026 AMBE+2 PC reference codec contributors
SPDX-License-Identifier: GPL-3.0-only
See NOTICE.md for scope and third-party material.
-->

# AMBE+2 出典台帳

版0.13 / 技術調査日: 2026-10-06 / 法的記録追補: 2026-10-09。技術開示と法的状態を別々に評価する。公報本文はTier 1、Google Patentsのlegal status/期限表示は集約メタデータであり、**公的登録簿による確認はUNVERIFIED**。以下の期限欄は観察した表示値で、法律上確定した満了日ではない。priority+20年を機械的に満了と扱っていない。

## 1. 使用資料と取得範囲

| ID | 資料・直接URL | 階層・版 | 採用した範囲 / 限界 |
|---|---|---|---|
| S01 | [TIA-102.BABA-A Vocoder Description](https://connect.tiaonline.org/viewdocument/tia-102baba-a-vocoder-descriptio) / [公式添付取得口](https://connect.tiaonline.org/HigherLogic/System/DownloadDocumentFile.ashx?DocumentFileKey=a342b734-cde0-e727-92fe-a89c97b73832&forceDialog=0) | Tier 1、2014-02、添付名に2014-02-25、162 PDFページ | 全文取得。Half-Rate §13..16、共有synthesis §11、enhancement §8、Annex A/C/I/L..S。旧Full-Rateのbit allocationは対象へ流用しない |
| S02 | [US8359197B2 Half-rate vocoder](https://patents.google.com/patent/US8359197B2/en) / [公報PDF](https://patentimages.storage.googleapis.com/f9/e9/ed/9b8caab62a713c/US8359197.pdf) | Tier 1公報、2013-01-22、27 PDFページ | Table1/2/6、Fig4/6、PRBA/HOC・gain・tone開示。S01との照合に使用。表差は保持 |
| S03 | [AMBE-3000F User's Manual](https://www.dvsinc.com/manuals/AMBE-3000F_manual.pdf) | Tier 1、DVSI公式、version4.0 October2021、115 PDFページ | §7.2/7.3、Table119/120、rate/FEC/互換性。内部実装資料ではない。rate33はtotal3600/speech2450/FEC1150。2400モードとD-STAR互換を区別 |
| S04 | [DVSI AMBE+2 / AMBE+2-AdV](https://www.dvsinc.com/soft_products/ambe_p2a.shtml) | Tier 1メーカー公開、ページ改訂日未明記 | 後発名称、追加機能と互換性の製品説明。内部アルゴリズムやDCR bit formatの証明には使わない |
| S05 | [ARIB STD-T98 公式概要](https://www.arib.or.jp/kikaku/kikaku_tushin/desc/std-t98.html) | Tier 1、2.0、2023-10-04 | 規格名、対象無線、改訂履歴。codec詳細は記載なし |
| S06 | [ARIB STD-T98 2.0 公式サンプル](https://www.arib.or.jp/image/kikaku/kikaku_sample/sample-std-t98-2.0.pdf) | Tier 1、22 PDFページ | 目次・概要を取得。第1編音声符号化章p.53、第2編p.69等の所在は分かるが章本文を取得していない |
| S07 | [CML CMX7241/CMX7341 FI-3](https://cmlmicro.com/Content/Downloads/CMX7241_7341_FI-3_ds.pdf) | Tier 1メーカー技術資料、D/7241/7341 FI-3/3、April2021 | Table5 Protocol Summary p.22、§6.7.2。T98/T102/NXDN、AMBE+2 EHR等の選択肢、無線framing。codecの全数値仕様としては使わない |
| S08 | [AOR AR-DV1 日本語製品資料](https://www.aor.co.jp/wp/wp-content/uploads/2017/07/AR-DV1_JP.pdf) | Tier 1メーカー公開、版日未確認 | 対応方式表のDigital CR、ARIB STD-T98、AMBE+2の採用例。特定codec rate/table同一性は示さない |
| S09 | [Espressif ESP32-S3 Datasheet](https://www.espressif.com/sites/default/files/documentation/esp32-s3_datasheet_en.pdf) | Tier 1メーカー、取得時v2.2、87 PDFページ | Features p.3..4、§4.1.1 single-precision FPU、512 KB SRAM。decoderの実測性能ではない |
| S10 | [US6199037B1](https://patents.google.com/patent/US6199037B1/en) | Tier 1公報 | joint subframe pitch/voicing。AMBE世代背景。Half-Rateの表をここから作っていない |
| S11 | [US6912495B2](https://patents.google.com/patent/US6912495B2/en) | Tier 1公報 | Speech model and analysis, synthesis, and quantization methods。V/UV/pulsedの背景。S01のbinary voicingへ三状態モデルを混ぜない |
| S12 | [US7970606B2](https://patents.google.com/patent/US7970606B2/en) | Tier 1公報 | Interoperable vocoder。可変rate/共有model/互換性、後発公報での引用を確認 |
| S13 | [US8315860B2](https://patents.google.com/patent/US8315860B2/en) | Tier 1公報 | Interoperable vocoderの継続案件。法律上のcoverageは未判断 |
| S14 | [US8036886B2](https://patents.google.com/patent/US8036886B2/en) | Tier 1公報 | Estimation of pulsed speech parameters。主にencoder推定、core復号への必要性は未確認 |
| S15 | [US8433562B2](https://patents.google.com/patent/US8433562B2/en) | Tier 1公報 | S14関連継続案件。後発pulsed改善を区別 |
| S16 | [US8200497B2](https://patents.google.com/patent/US8200497B2/en) | Tier 1公報 | Synthesizing decoded samples corresponding to a voicing state。別モデル/合成の背景。S01へ置換しない |
| S17 | [US8595002B2](https://patents.google.com/patent/US8595002B2/en) | Tier 1公報 | Half-rate vocoder継続案件。S02の開示と権利状態を混同しない |
| S18 | [JP4101957B2](https://patents.google.com/patent/JP4101957B2/ja) | Tier 1公報 | pitch/voicing joint quantizationの日本案件、国別記録 |
| S19 | [JP4166673B2](https://patents.google.com/patent/JP4166673B2/ja) | Tier 1公報 | interoperable vocoderの日本案件、国別記録 |
| S20 | [JP2004310088A](https://patents.google.com/patent/JP2004310088A/ja) | Tier 1公報、経過表示は集約メタデータ | Half-rateの日本公開。訂正公報A5あり。A02拒絶査定・効力日2010-07-02を2026-10-09に確認。Pending表示との不整合、確定状況等は§2.1 |
| S21 | [JP6431578B2](https://patents.google.com/patent/JP6431578B2/en) | Tier 1公報 | DCR応用機器の文脈、ARIB STD-T98とAMBE+2の記述。DVSI codec本体特許として扱わない |
| S22 | [US12462814B2](https://patents.google.com/patent/US12462814B2/en) | Tier 1公報、2025-11-04 | Bit error correction in digital speech。候補初段コード語と他コードの距離を組み合わせる改善。S01/旧特許を引用。基本Golay復号と同じだとは判断しない |
| S23 | [US20250336405A1](https://patents.google.com/patent/US20250336405A1/en) | Tier 1公開公報、2025-10-30 | Voicing Smoother。confidence/前frame/共通patternによるvoicing改善。S01のEq112の正式訂正ではない |
| S24 | [mbelib README](https://github.com/szechyjs/mbelib/blob/master/README.md) | Tier 3 | READMEの由来・注意書きのみ。decoderソース、table、式、既知出力を抽出していない |
| S25 | [DVSI公式documents](https://www.dvsinc.com/products/docs.shtml) | Tier 1公開索引 | S03が公式公開物であることの確認 |
| S26 | [US11715477B1](https://patents.google.com/patent/US11715477B1/en) | Tier 1公報、2023-08-01 | Speech model parameter estimation and quantization。励振強度の量子化重み/推定改善。S01 tableと同一との認定なし |
| S27 | [US12451151B2](https://patents.google.com/patent/US12451151B2/en) / [公開公報US20230326473A1](https://patents.google.com/patent/US20230326473A1/en) | Tier 1公報、2025-10-21 / 2023-10-12 | Tone frame detector for digital speech。bitstream中のtone/data候補の距離・閾値による検出改善。toneの音響encoder検出とは別 |

Tier 2資料からdecoderの不足式・codebookを補ったものはない。名称検索で得たblogや自動生成解説には48/49 bitやP25 Phase1/2の混同が見られ、core出典に採用しなかった。第三者実装との出力比較は未実施で、THIRD_PARTY_ONLYのcore項目はゼロ。

## 1.1 旧公式規格の追加照合と比較範囲

| ID | 資料・URL | 階層・版・位置 | 使用範囲 |
|---|---|---|---|
| S28 | [TIA公式 BABA公開ページ](https://connect.tiaonline.org/viewdocument/tia-102baba-vocoder-description)、添付TIA-102.BABA-1 | Tier1標準、2009年7月、内部版1.0.6/2009-06-24、56PDFページ、印刷page+11 | Annex H p.41のsymbol34=c0(6)、Eq27 p.10のm総和、§4.3.2/4.4のHOC前向き/逆操作、親規格合成参照、全数値表比較 |
| S29 | [同じTIA公式公開ページ](https://connect.tiaonline.org/viewdocument/tia-102baba-vocoder-description)、添付TIA-102.BABA_2003.pdf | Tier1標準、2003年12月、本文Version1.4/1995-11-01、138PDFページ、印刷page+16 | S28参照先Chapter11。Eq119/120 p.58..59のhalf-open、Eq125 p.59の正指数IDFT、Eq136 p.61の二次位相、Annex A p.64初期値 |
| S30 | [PN-3-3633-AD1公開草案ミラー](https://www.gbppr.net/gerp/TIA-102.BABA-1.pdf) | 原資料はTIA草案Version1.0.5/2009-04-27、51PDFページ、印刷page+8。配信元Tier3、正式版ではない | Eq5のharmonic l欠落とEq37のHOC条件が草案にもあることだけを比較。公式版にない式/値を採用していない |
| S31 | [OpenBLIP25 blip25-mbe README](https://github.com/OpenBLIP25/blip25-mbe/blob/main/README.md)、[blip25-vocoder README](https://github.com/OpenBLIP25/blip25-vocoder/blob/main/README.md) | Tier3、READMEの由来欄のみ | audio engine/tableがfirmware/逆解析由来と明記されるため、decoder source/table/fixtureを取り込まず除外。core技術根拠に使わない |

S28/S29は公式landingから添付を取得。S28のDocumentFileKey=`bd8ad4ca-d732-56f3-421e-fa6d8a61fa1d`、S29=`b84034fd-c8df-6057-0987-233cc33c6a94`。公式DownloadDocumentFile.ashx endpointによる取得で、会員ページ/SDK/非公開vocoderを探索したものではない。S30は証明書チェーン検証に失敗し、公開PDFの読み取りだけを証明書検証を省略して取得したため、公式配布物と同じ取得信頼度にはしない。

S28↔S01比較: PITCH120、VUV32、BLOCKS48、GAIN32、PRBA24 512、PRBA58 128、HOC32/16/16/8の全行で数値一致。S28 interleave36行と本書附録Cも全行一致/72独立cell。旧公式規格の明示定義を採用した。訂正根拠は画像で確認し、S29の特殊fontによる抽出の乱れと区別した。

統合した本書profileはTIAの公式訂正版ではない。pitch/HOCのDERIVED_RULEは一次定義からの数学的導出でINFERRED、製品一致UNVERIFIED。S30を調べてもmixed voicing欠落は解決しなかった。S02 Eq2のoffset区間と単純500Hz候補には反例があり、流用できない。

## 1.2 版0.3の追加調査

| ID | 資料・URL | 階層・位置 | 使用範囲 |
|---|---|---|---|
| S32 | [US7634399B2 — Voice transcoder](https://patents.google.com/patent/US7634399B2/en) | Tier1公報、2009-12-15、Fig.5 voicing band conversion unit535の説明 | 3600/2450と8帯域、MBE再構成、合成の改善を区別。harmonic→Half-Rate列の丸め/offsetは開示されずU-004を閉じない |
| S33 | [Ali Ekşim / Hasan Yetik, Performance Improvement of AMBE 3600 bps Vocoder with Improved FEC](https://personales.upv.es/thinkmind/AICT/AICT_2017/aict_2017_3_10_10020.html)、[5ページPDF](https://personales.upv.es/thinkmind/dl/conferences/aict/aict_2017/aict_2017_3_10_10020.pdf) | Tier2研究論文、AICT2017、著者TUBITAK-BILGEM、2017-06-25、§II..IV | 著者のFEC/PESQ実験報告。49bitを48bitへ減らす提案は標準Half-Rateとは別。MOS表/bit確率/BER曲線だけではdecoder PCM oracleにならず、core仕様へ採用しない |
| S34 | [How AMBE Works — scope/provenance](https://rcludwick.github.io/how-ambe-works/) | Tier3著者サイト、review表示2026-08-10、What this site is/not欄のみ | 著者は公開資料/正規chipの測定のみ、codec sourceを使わないと説明。ただしD-STAR/旧AMBEが対象でHalf-Rate mechanismを対象外と明記。技術章/コード/データを本書へ取り込まない |
| S35 | [Justia US12694884 — Voicing smoother](https://patents.justia.com/patent/12694884)、[対応出願の書誌](https://patents.justia.com/patent/20250336405) | 集約サイトの書誌確認のみ、Tier3メタデータ | S23が2026-07-28に登録されたとの表示を発見。登録公報のkind/本文と公的登録簿は取得できずUNVERIFIED。技術根拠は引き続きS23公開公報 |

S02 Eq2を高解像度PDF画像で再照合しfloorと厳密区間を確認。S17/S20の関連公報もdecoder境界の不足を閉じなかった。S28 §4.2 p.6/PDF17、§5.5..5.7 p.17..18/PDF28..29、§7.2/7.3 p.21/PDF32を追加確認。S29 Chapter4 p.6..7/PDF22..23は画像で8kHz/値域−32768..32767/0dB利得を確認した。S28/S29再取得hashは前回と一致。

S28のadaptive smoothing使用という説明は§5 p.13/PDF24にあるが、同文書はHalf-Rateのε4対応を定義しない。参照漏れを「smoothing不要」と読み替えない。既知のεT≤4/更新後εR≤.005分岐だけを本書§12.2へ採用し、toneの相対レベル比と絶対校正を分離した (DEC-070..074)。

## 1.3 版0.4の追加調査

| ID | 資料・URL | 階層・版・位置 | 使用範囲 |
|---|---|---|---|
| S36 | [NASA NTRS: Decoding of 1/2-rate (24,12) Golay codes](https://ntrs.nasa.gov/citations/19890018520)、[公式PDF](https://ntrs.nasa.gov/api/citations/19890018520/downloads/19890018520.pdf) | Tier2原著の一次研究、T.-K. Truong / I. S. Reed / X. Yin、TDA Progress Report42-97、1989-05-15、p.202..207、公式PDF7page（末尾Appendix重複） | §III p.202..203/PDF1..2、Fig.1 p.206/PDF5で、23bit復号とparityによる3誤り訂正/4誤り検出を確認。一般Golayの手法でDVSI内部実装ではない。S01のbit順への適合とfailure時報告契約は本書のSPEC_DECISION |
| S37 | [NTIA TR-13-495, Intelligibility of Analog FM and Updated P25 Radio Systems in the Presence of Fireground Noise: Test Plan and Results](https://its.ntia.gov/umbraco/surface/download/publication?reportNumber=TR-13-495.pdf) | Tier1政府の自らの試験報告、David J. Atkinson / Andrew A. Catellier、May2013、145PDFpage、印刷page+19 | §1.2 p.3/PDF22、§2.2.1 p.10..11/PDF29..30、Figure5。HR referenceのDSP1.60/PC1.40e、soft8bit/AGC off、codec外filter/rate変換の識別。algorithm/codebookは取得していない |
| S38 | [NIST Modified Rhyme Test Audio Library](https://www.nist.gov/ctl/pscr/modified-rhyme-test-audio-library)、[PSCR Test and Results Files](https://www.nist.gov/ctl/pscr/pscr-test-and-results-files) | Tier1試験実施機関の公開案内、更新2023-02-23 / 2024-11-06 | processed音声/結果データの入口を確認。WAVとcsv/mat/xlsの説明、内部R&D用途の条件あり。対応codecbitはページに示されず、archive内は未調査。パッケージは取得せず、bit→PCM oracleとして採用しない |
| S39 | [TIA-102.BABG公式販売目録](https://store.accuristech.com/standards/tia-tia-102-babg?product_id=2592322) | Tier1発行者販売目録、2010-03-01、33page、本文未取得 | Half/Full-Rateのencoder/decoder performance試験とadditional contentの存在だけを確認。追加contentのbit/PCM対応はUNKNOWN。購入/DRM導入/認証回避は行っていない |

S36のFig.1はPDF画像でも確認し、S01のG23/G24行列からsyndrome/cosetを検算した。最短候補がdistance4の場合にどの候補を選ぶかと、そのPNで報告するε1を具体化した。候補の選択を標準の指定値に格上げせず、手続きIDで区別する。S01 §14 p.66は最大訂正/検出能力を要求する一方、特定復号方式を指定しない。

S01 Annex K p.114..117の合成図とp.119..120のsmoothing図を画像照合した。後者はFull-Rateのb0/quality閾値なのでHalf-Rateのフレーム判定へ取り込まない。repeat迂回の図とHalf-Rate §14.6のモデル反復を照合できるが、一般SE/vbar/mute復帰を完全に定める証拠には足りない。

U-004について欧州の関連公報[EP1465158B1](https://patents.google.com/patent/EP1465158B1/en)も確認したが、S02と同じoffset帯域の開示であり、標準のj_l欠落を訂正する新根拠は取得できなかった。独立した別のdecoder境界定義として採用しない。TIA公開library一覧ページはHTTP200を確認したが、静的HTMLから該当文書の追加リンクは取得できず、S39の本文・追加資料を取得したとは扱わない。

## 1.4 版0.5の追加照合

| ID | 資料 / 公開場所 | 取得範囲・階層 | 使用範囲 |
|---|---|---|---|
| S40 | [US20230043682A1 — Reducing Perceived Effects of Non-Voice Data in Digital Speech](https://patents.justia.com/patent/20230043682) | Tier1公報本文の再掲載、出願2021-07-28、公開2023-02-09、Description/Claims/書誌を閲覧。公報画像は未取得 | Half-Rateの予約pitchによるrepeat、quantizer状態維持の説明を照合。後発の非音声データ挿入技術であり、旧規格のmixed map/tone/smoothing/全PLC stateを訂正しない |
| S41 | [DSP Innovations AMBE+ DMR/dPMR Vocoder製品説明](https://dspini.com/vocoders/lowrate/dmr-lowrate/dmr-ambe-3600) | Tier1メーカー自身の公開説明、ページ更新表示2025-09-02、Technology Features/Downloadsを閲覧。source、評価ソフト、音声archiveは未取得 | 2003/2009規格とAMBE-3000 Rate33での互換性試験をメーカーが主張。一方でanalysis/synthesis改変も明記。bitstream/PCM一致の根拠とは扱わない |

S01 p.44/PDF58を同じSHA-256の公式公開PDFから再取得し、Eq112..116をページ画像で確認した。Eq113はdecoded v_l=1なら比較の真偽にかかわらずvbar_l=1。Eq115は既知τprevがあれば高誤り率の履歴を更新できる。これらからTRACKED-ALLVの限定経路を導出した (DEC-084..086)。ε4のHalf-Rate対応を発見したという意味ではない。

S40はinvalidで前モデルを再利用しquantizer状態を保持することを説明するが、SE/τ/vbar/comfort RNG/tone復帰を網羅しない。追加の非音声data packet/FECを標準voice decoderへ組み込まない。S41の公開audioは互換性/品質の比較資料であり、別合成と追加AGC/NCSE等の有無を区別する必要がある。公開Downloadsにencoded bit対データの存在は確認できず、問い合わせ・購入・評価ソフト取得は行っていない。

TIA公式libraryの静的HTMLに続き、2026-10-06に未ログインのサイト内検索UIを確認した。検索語BABGで6件が表示され、TSB-102-C/DとTR8 projects/docsが該当したが、結果にBABG本文/追加データはなかった。Vocoderの上位結果は既取得のBABA-A/BABA-1と一致した。これは当日の検索結果の記録で、全検索結果・非公開領域・規格全改訂の網羅調査ではない。S39本文未取得の状態を維持する。

## 1.5 版0.6の追加調査

| ID | 資料 / 公開場所 | 取得範囲・階層 | 使用範囲 |
|---|---|---|---|
| S42 | [WO2021142198A1 — Speech coding using time-varying interpolation](https://patents.google.com/patent/WO2021142198A1/en) | Tier1公開公報本文/書誌、優先2020-01-08、出願2021-01-08、公開2021-07-15。Description/Claims閲覧、PDF/国別登録本文未取得 | TIA Half-Rateの量子化を参照する後発方式だが、N subframesからP<Nの時間点を選ぶ追加表現。旧72/49bitのmixed割当/ε4/tone stateの訂正として採用しない |

S01は同じ公式公開URL/SHA-256から再取得し、p.44/PDF58 Eq112..116とp.59/PDF73のmixed式を再照合した。後者は引き続きharmonic番号が欠落しており、S02/S17/S20/S32/S42と今回の公開検索から正式訂正を取得できなかった。これは資料不存在の証明ではない。新規の確定範囲はEq112/113の全候補で結果が一致する条件、既知τ履歴、Table19/20の構文/保護bitである。§11/11.1 p.51/PDF65の本文も合成にsmoothed vbarを使うと確認した (DEC-089..092)。

S42のGoogle表示Ceased/2022-07-08 anticipated expirationはPCT案件の表示であり、国別family全体の権利消滅とは解釈しない。EP4088277B1へのfamilyリンクは見えるが、登録本文/公的statusは未照合。追加の補間/時間点情報を旧フレームに挿入しない (DEC-093)。

S38のNIST Test and Results Filesページではダウンロードをlicense同意とする文言を確認した。公開ページの閲覧に留め、archive/追加データの取得はしていない。公開音声の存在から同一profileのbit→PCM対を取得済みとは扱わず、U-014を維持する。

## 1.6 版0.7の追加調査

| ID | 資料 / 公開場所 | 取得範囲・階層 | 使用範囲 |
|---|---|---|---|
| S43 | [EP1748425B1 — Speech decoding](https://patents.google.com/patent/EP1748425B1/en) | Tier1登録公報本文、優先2003-04-01/表示出願2004-03-26/登録公報2009-06-03、Description/Claims/書誌を閲覧。PDF/EPO登録簿は未取得 | 逆量子化/共有合成/49bit tone形式を追加照合。mixed harmonic列、ε4、直接tone phase/復帰stateの正式訂正は取得できず、既存表を置換しない |

S03はDVSI公式URLから再取得して既存SHA-256と一致した。公開host仕様の§4.4 (p.31/PDF42)、packet mode (p.44..45/PDF55..56)、protocol (p.59..88/PDF70..99)、rate表 (p.91..94)、errata (p.99..100/PDF110..111)を追加確認した。Table33/64/65/109とerrataはページ画像で照合。原本のconfidential表記があるが、今回はメーカーの既公開マニュアルのみを閲覧し非公開SDK/実装を取得したものではない。原本/抽出全文/画像は納品しない。

確定したのはpacket/codec modeでmissingの起動条件が異なること、INIT→RATEの古いrelease依存、PCM/controlのMSbyte順、gain0/linear設定、status/tone報告とtone制御の境界である。Table106と109のSAMPLES ID (0x30対0x03)、channel0 field長の不整合は併記し、未観測の実機受理をCONFIRMEDにしない。CHANDとTIA各bitのadapter対応も未確認。TEST_PLAN §7.2..7.4の全hexは未送信の式由来fixtureである (DEC-094..098)。

S27の改良tone detectorは候補frame距離/confidenceと前tone履歴を使う。旧規格の4コピー投票や音響位相を訂正する根拠として採用しない。S43のdecoder記述もU-004/010/012/013を閉じなかった (DEC-099/100)。公開検索に現れた第三者ソース/codec解説のコード・表・出力は新規core根拠へ取り込んでいない。

## 1.7 版0.8の追加調査

| ID | 資料 / 公開場所 | 取得範囲・階層 | 使用範囲 |
|---|---|---|---|
| S44 | [AMBE-3000R User's Manual](https://www.dvsinc.com/manuals/AMBE-3000R_manual.pdf) | Tier1メーカー公式、v2.5/2022-01、107PDFページ、印刷page+11。host field/具体例/rateを確認 | Table108/113のSAMPLES03、channel0 no dataのlayoutと本文の矛盾。Fとのtone制御差を保持 |
| S45 | [AMBE-4020 User's Manual](https://www.dvsinc.com/manuals/AMBE-4020_manual.pdf) | Tier1メーカー公式、v2.6/2021-10、128PDFページ、印刷page+11。p.93/104..105のhost定義/例を確認 | PKT_SAMPLES03、DCONTROL06、例のlength16対掲載14byte。別host仕様を3000Fへ混ぜない |
| S46 | [USB-30xx / USB-3000 RC User's Manual](https://www.dvsinc.com/manuals/USB-3000_Manual.pdf) | Tier1メーカー公式、v2.6/2023-09、77PDFページ、本文印刷page+12。§4.1/5.1/5.3/5.6..5.8を確認 | chipとのpacket互換、FEC-only repeaterと再量子化converterを分離。Frame AnalyzerをMBE parameter dumpと推定しない |

3資料ともS25の公式documentationリンクから取得した。S44 p.84/PDF95、S45 p.93/PDF104とp.104/PDF115は画像で照合し、S44例の0x40/03とheader長の整合、S45例の2byte不足を検算した。S03のSAMPLES03は複数の具体的定義で補強されるため測定referenceの根拠を更新したが、矛盾するsummary表と実機未検証を併記する。新規source/firmware/評価実装/driver/音声archiveは取得していない。

S46のRCは純FEC境界を照合する機会を示すが、公開本文からFEC-onlyの具体的なmode選択を完全に復元していない。掲載RC enable/rate commandを勝手にFEC-only手順と認定しない。rate変換結果と内部モデルのhost直接観測も区別する。mixed VUVの正式訂正・独立bit対vectorは追加取得できず、U-004/010/012/013/014のcore不足は継続する。

## 1.8 版0.9のtone分類監査

新規sourceは追加せず、S01/S28の公式公開PDFを同じURLから再取得し既存SHA-256と一致した。S01 §16 p.73..75/PDF87..89、Tables15/18 p.67..68/PDF81..82、S28 §7 p.19..21/PDF30..32を再照合した。tone伝送/再生成/voice配置と旧tone表のページ画像で、抽出上だけの問題でないことを確認した。

**本書の従来の説明を訂正した。** 「marker63とvoice配置からb0=126..127になる」という版0.8以前の§11の説明は誤り。専用tone配置へvoice表を誤適用した値は120+((ID4>>4)&7)であり、全120..127が生じる。S01 §16とS28 §7はmarkerを直接判定しtoneではvoice表を無視すると明記する。一方で同じ段落のb0=126/127との等価性記述は配置から成立せず、§16.2/§7.2の120..127と一致する専用layoutを採用する。正式errataの発見とは扱わない (DEC-106/107)。

S28 p.21/PDF32のAD LSB文章はbit5だが、Table10はbit4。S01 p.75/PDF89のTable20と文章はbit4で一致し、bit5はID4(0)を占有する。bit4という既存抽出規則を保持し、旧文章の相違を記録した (DEC-108)。分類32768組と一致tone構文32768組の整数検査をTEST_PLAN §6.3に追加した (DEC-109)。tone周波数/構文の確定と直接PCM/stateの未確定は分離する。

混在VUVの追加公開検索では、既照合のHalf-rate/Voice transcoder公報・草案等を再確認する結果で、正式なharmonic列割当の訂正を取得できなかった。第三者コード/表をcoreへ採用していない。今回のcore上の進捗は分類矛盾の訂正であり、任意speech/全特殊stateの完成ではない。

## 1.9 版0.10の停滞原因の再監査

S01/S29を公式公開endpointから再取得して既存hashと一致した。S01 §2 p.3/PDF17と共有モデル/合成、Half-Rate error/smoothingへの参照、S02 Fig4/Eq2の作用域を再確認した。新規source/third-party実装は追加していない。

S02 Eq2はencoderがenergy/error metricを集計する区間で、標準decoderのj_lを直接指定したものではない。旧調査はこの逆式Bと欠落lの補正候補Aを同じ確定度のdecoder候補として扱い、公式訂正/製品一致の取得まで参照規則を固定しなかった。版0.10は公開公報のnominal8×500Hz区分を明示選ぶHR-PUBLIC-500HZ-v1を定義した。harmonic中心周波数と区分からj=floor16lfを導出し、整数式とchecksum/中間fixtureで再現可能にした。TIAへのtransferはINFERRED / SPEC_DECISION、公式corrigendum/製品一致はUNVERIFIEDのままである (DEC-110..112)。

S01 §2 p.3はSections9/11をHalf-Rateにも使うと明記する。これを拾い落とし「Chapter9の適用自体がUNVERIFIED」とした表現を訂正した。残る不足は、HRのε0/ε1だけの定義と共用Eq112のε4との接続、およびτ初期値などの具体的変数である。共有章を無効にする根拠へ読み替えない (DEC-113)。

元の依頼§1/17/19は合理的なINFERREDとPCM非完全一致時の比較を許す。参照規則を固定する作業と独立適合の検証を分け、未取得bit対/特殊stateの証拠は引き続き必要とした (DEC-114)。公開原本にない値を都合よく0で補完したものではない。

さらにS01の実bit配置/表からclean→quality(3,2)のuniform入力を構成した。Eq112のε4値によってl1/l2/l4のvbarが異なることを示し、τ/scaleでも差が消えないと検算した (DEC-115、本書§8.3/TEST_PLAN §4.5)。これは欠落変数が実際に一意性を阻害する反例で、実機ε4の観測ではない。mbelib READMEも再確認したが、code/PCM/tableを新規根拠へ採用していない。

## 1.10 対応データを使う調査への切替（2026-10-06追補）

| ID | 資料・直接URL | 取得範囲 | 判定と限界 |
|---|---|---|---|
| S47 | [NTIA/ITS — Test Audio and Results Files](https://its.ntia.gov/research/qoe/audio-quality-research/public-safety-audio-quality/mrt-library/test-audio-and-results-files) | 公開HTMLの用途、収録形式、取得手順を閲覧。archive未取得、同意操作なし | 機関自身の案内では試験音声WAVと聴取結果csv/mat/xls。codecbit対の配布を確認できなかった。既知のNIST入口とは別URLだが、新たなbit→PCM oracleを取得したことにはならない |

S47のarchive閲覧はライセンスへの同意を伴う。今回は公開説明だけを調べた。内容未取得なので「bitstreamは絶対に含まれない」とは結論しない。S39の販売ページ検索結果も再確認したが、additional contentのファイル一覧・対応bit列・sample-level期待PCMは未取得。購入すれば残る式が必ず確定する、とは判断できない (DEC-116)。

当初はユーザーの存在報告を取得候補証拠 `EV-USER-001` として記録した。版0.11で保存先が提示され、実ファイルをS48として実読した。以下が現在の取得状態であり、存在報告だけだった状態を更新する (DEC-117..123、TEST_PLAN §7.6..7.8)。

## 1.11 ユーザー提供の対データ監査（版0.11）

公開用整理: S48の保存先・録音日時・チャンネル・周波数を含む元ファイル名を汎用表記へ置換した。以下の `orig_s48*` は公開文書上の識別名であり、原本のリネームではない。ハッシュ・サイズ・検査結果は保持する。

| ID | 資料 / capture | 取得範囲 | 階層・採用範囲 |
|---|---|---|---|
| S48 | ユーザー提供README（非公開試験データS48の `README.txt`）、同directoryの9ファイル。capture ID=DATASET-T98-S48-v1 | 全9ファイルのbytes/hash、両bin/frames/JSON/T98raw対応、WAV/raw metadata/sample一致、既知公式bit/FEC式との照合。原本への変更なし | 入力/音声はユーザー提供の観測資料。基準PCM/添付誤り数の生成元はREADMEによればmbelib/pyambelib、THIRD_PARTY_ONLY。公式/DVSI実機PCMとして採用しない |

READMEは対象captureが平文、90×80ms=360×20ms、mbelib decode_3600の無加工PCM、mbe_setThreadRngSeed(1)、先頭から単一decoderで処理、と記載する。これらは**提供者の生成記録**で、version/build/options/実際のreset状態は未取得。受入時点ではREADMEの再decode一致は提供者の検査報告だった。後続§1.12でこちらも既存DLLの両経路を再実行し、全PCM一致を確認した。49bitファイル名のthumbdvを、ThumbDV機器で生成したPCMの証拠としない (DEC-119)。

| filename | bytes | SHA-256 |
|---|---:|---|
| ambe2450_49bit_thumbdv.bin | 2520 | ce1c838cf7c473bc51744258b19b84bfbd1e91140b1782dfbe9a28a6e691ec57 |
| ambe3600x2450_72bit.bin | 3240 | 96bbf3488bf1c31e9819be8ea10c27edc81a0b814cd478ac8e0e62fb2ea245d0 |
| frames.txt | 42234 | 52a8f5c30741719403b583ce5d1aa5d9594bd3f18aa0e455b04c3777465070e8 |
| orig_s48.jsonl | 28443 | aae74de6da94a03c08e381fc495696ebad5784f9e46d9bcecfbd7b8943eb71ec |
| orig_s48.t98raw | 3292 | 982567944e73dfcfeb0054b2bc0f27990e0c47db8943b677cfed6d89ac98f58e |
| orig_s48_live.wav | 115244 | 518f8d371e2e1214078f519eca156d6b6a91909f5f8e46cffe1897d512c792a2 |
| README.txt | 3235 | 9c12b5d0b4cc8d45826bb4fdd57f2accb7e207b53fa5b47be5d9d1c43e23f097 |
| ref_pcm_8k.wav | 115244 | 77c2ac60261ef7b1799d84d952fae1ee0578e290eb4cf5cfbd71a57b83189256 |
| ref_pcm_8k_s16le.raw | 115200 | b071f68903e41f33ce11df590f668489af209ee4772ad633110f4951c0467575 |

観測結果: input72は本書DIBIT36、添付49bitはINFO49の18/18/13bit行の列読み転置。公式bit/FEC定義から独立に候補語を復元し、転置後の添付49bitと360/360一致した。先頭352frameは無訂正の2保護語。末尾8frameで第三者error reportとの意味差を検出し、末尾4frameは本書strict quality-invalidと判定する。JSON soft_fec.blocksは末尾8frameでrawと異なり、末尾4frameは候補情報語も異なる。JSONを「rawと同じファイルの別container」と扱わない (DEC-120/121)。

PCMはWAVのdataとraw全115200bytesが一致し、57600sample/8kHz/mono/PCM16、7.2秒。liveは長さ・形式が同じだが内容は異なる。refの由来はPAIR-THIRD-PARTY、liveはREADMEの記載によりPAIR-PROCESSEDで、いずれも独立製品適合oracleの代用にはしない。PCMサンプル統計はTEST_PLAN §7.8で記録する。基準PCMを新しい仕様定数へ逆算して取り込んでいない (DEC-122)。

通常VOICE clean領域には151 mixed frameがあり、149frame/192harmonicでM500と旧比較候補Bに差が出る。残る全state/tone/ε4へ十分な識別caseがあるとは判断しない。ユーザーは正規機器の別PCMはないと回答し、mbelib参考使用を指定した。後続§1.12でその調査を行った。第三者source/firmwareを読まず、既知規格式と入力データの算術照合のみ行った (DEC-123)。

## 1.12 mbelibを実装参考に使う調査（ユーザー指示、版0.11追補）

ユーザーは正規AMBE機器で変換した別PCMはないと回答し、mbelibを実装実現への参考情報として使うよう指定した。S48の音声を比較基準に固定し、該当実装のsource/APIを調べる。一次資料のcoreを第三者コードから転記せず、第三者固有の処理はTHIRD_PARTY_ONLYとして差分を記録する。正規機器データの取得を今回の参考調査の停止条件にしない (DEC-124)。

| ID | 資料・snapshot | 閲覧/実行範囲 | 限界 |
|---|---|---|---|
| S49 | ローカルpyambelib wrapper（`<PYAMBELIB_DIR>/src/libambe_wrapper.c`）、同packageのvendored mbelib-neo / [公開mbelib-neo](https://github.com/arancormonk/mbelib-neo) / [公開旧mbelibの2450処理](https://github.com/szechyjs/mbelib/blob/master/ambe3600x2450.c) | wrapper、local 2450/common/ecc/core/adaptive/UV sourceの該当経路を閲覧。既存_libambe.dllを明示指定してS48両入力からPCMをメモリ内で再生成・照合。install/build/新decoder作成なし | Tier3の実装参考。local vendorは改変版でcommit/build flags未取得。旧mbelibと現行公開neoを同じbinaryと扱わない。sourceの全表は取得/転記せず、core数値表は既存一次資料を維持 |

ローカルheaderのversion既定は0.0.0-devで、S24の1.3.0をこのDLLのversionにしない。MBELIB_VERSIONのbuild定義/commitはUNVERIFIED。source fileのhashとDLL hashで今回の比較対象を固定する。公開neoのGPL-2.0-or-later表示とlocal SPDX/COPYRIGHTも閲覧した。比較調査でコードを成果物へコピーしたり、包括的な利用許諾の判断をしたりしていない。

基準root=`<PYAMBELIB_DIR>/`（公開文書用の汎用表記）。

| root相対path | SHA-256 |
|---|---|
| src/pyambelib/_libambe.dll (452222byte) | 0de961ce2016078290dd17242b0c8dc994774461247aaca14597317dcf26b17a |
| src/libambe_wrapper.c | 4959bbf24c38b65dd90c5c46a22fbefcf1aeb30545f0edc9c4a9f70641017ecf |
| src/pyambelib/__init__.py | bec288746b1ee168c1719b7b73809f2792ce1a889e029a6f9883f3bf78601baf |
| vendor/mbelib-neo/src/ambe/ambe3600x2450.c | a63cb3f1c27efa547e4df75f59eec6c843592e8d55ebf4b4e88b066da55395c6 |
| vendor/mbelib-neo/src/ambe/ambe_common.c | 0c2808b73817271f43b226f0bfef56ff6b21427885c6c51c080d67906f989331 |
| vendor/mbelib-neo/src/ecc/ecc.c | f5cbe14aedf155108d70dcdc560ffae63dc8f8e1a0efc6e163e80894857c5bc7 |
| vendor/mbelib-neo/src/core/mbelib.c | 4f0872048a01dac517307875f1bf8d2945b722157f63caa76e13dd84c9d1d026 |
| vendor/mbelib-neo/src/core/mbe_adaptive.c | c02b1ff4f6b4a14fbd39b3822f51d996d9ffe2e81fe9a674d53c966c03fb1b97 |
| vendor/mbelib-neo/src/core/mbe_unvoiced_fft.c | ed0ec7aa3ae6271ce2c148cecfa0767a88e723f122e7135b2a827878c4079e3d |
| vendor/mbelib-neo/src/internal/mbe_adaptive.h | 577726b70ba903ce1a29eaab397f78c1a3e0ffe153f9057e4e18a68d838be499 |

S49のECCは変更されたinformation部分のbitを主に数え、C0に追加parity処理もある。本書の全符号語距離とは意味が違う。一次行列で得た候補uとraw information部の差からこの報告を独立算出し、S48 frames.txtの360件すべてを説明した (DEC-125)。Q転置はlocal wrapperの配置とも一致するが、Qを最初に同定した根拠はS48と一次規格の独立照合である。

既存DLLの72bit経路と49bit+添付誤り数経路を、各々seed1/新contextで先頭から再実行すると、両方ともref raw全115200byteに一致した。期待hashはS48と同じb071f689…0467575。これは第三者基準の再現であり、独立decoderやDVSIの適合試験ではない (DEC-126)。source snapshotがこのDLLを完全再buildできることまでは検証していない。

local sourceではM500型raw VUV、HOCのC3..6配置が本書の導出と一致する。一方、ε4役のfieldをAMBEで0にしτを20480で初期化すること、silenceの周波数/L/保存state、初期model/noise、exp2使用、wrapperのfloat→short等に差がある。これらは「第三者実装が選んだ解釈」の参考で、標準未定義の項目をCONFIRMEDにしない。無加工PCMという記録もwrapperの出力変換まで含めて解釈する (DEC-127、TEST_PLAN §7.9)。

## 1.13 固定codec対象と追加参照選択（版0.12）

ユーザーは3600×2450、72bit/49bit、20ms、8kHz PCMを対象として明示した。これを本書§1の対象契約に固定した (DEC-128)。

S49で明示されるε4役=0/τ初期20480を第三者参照選択として採り、一次資料の通常VOICE/SILENCEに接続したHR-PUBLIC-E4ZERO-v1を追加した。全通常b1/15 valid quality、初回T5、VMの中間閾値を一意に処理できる。一次規格の正式定義や全stateまで確定したものではない。code/table転写ではなく、2選択の出典を明記した式の再構築である (DEC-129)。

S49 local coreのtone rendererを追加閲覧し、同DLLに公開wire配置由来の6caseを与えた。ID64のAD80/100は相対peak比約1.24991、一次式は約5.14044で相違する。2対2コピーは当該条件でID1側の結果となった。source snapshot/DLL hashは§1.12と同じ。6caseの入力・出力hash・条件はTEST_PLAN §7.10.2。第三者処理を盲目的に一次coreへ採用しないための具体的な比較で、DVSI測定ではない (DEC-130)。

通常域の実装判断は拡張したが、一次規則に反するneoのerasure/ミュート/tone振幅はそのまま採用しない。残る全状態更新と復帰を個別に根拠付けする (DEC-131)。新しい独立decoder、firmware、SDK、音声ファイルは作成/取得していない。

## 1.14 特殊経路の一次再照合と参照契約（版0.13）

| ID | 資料 | 取得範囲 / 使用 |
|---|---|---|
| S50 | [Oracle Java SE8 Random API](https://docs.oracle.com/javase/8/docs/api/java/util/Random.html) | provider自身の正式algorithm。setSeed/next/nextFloatの48bit LCG/24bit格子を確認。AMBEの規格ではなく、選択するcomfort generatorの一次根拠 |
| S51 | [ITU-T P.310 (05/2000)](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-P.310-200005-S%21%21PDF-E&lang=e&type=items) | 32PDFページ、Annex B.3 p.13/PDF18。µ-lawの最大正弦レベルと0dBm0の3.17dB差の文脈を照合。直接AMBE toneの整数anchor/dual配分を規定するものではない |

S01/S28/S29は公式endpointから再取得し、§4の既存SHA-256と一致した。S01 §14.6/14.7 p.71..72/PDF85..86、§16.3 p.75/PDF89、S28 §5.5..5.7 p.17..18/PDF28..29/§7.3 p.21/PDF32、S29 Chapter4 p.6..7/PDF22..23を再読。S01 p.72/p.75は画像でもbypass/[-5,5]/ID255を確認した。原本・ページ画像は成果物へ添付しない (DEC-132)。

S49のpublic APIと公開structに基づき、既存DLLのstateをcaller-owned bufferで確認した。public headerのSHA-256は `887dab1be33f6c6b4073c588df31c5df60f7f17c7b8b5869685b5a5360be5509`、このlayoutのmbe_parmsは2608byte。API用bufferは各65536byteとして確保した。先頭のω/L/γなどのdecode結果でlayout解釈の整合を確認し、観測field/条件はTEST_PLAN §7.11に記録する。sourceとbinaryの全rebuild対応や他ABIは未検証。

追加API観測は、c0低4bitのdistance4をnative ECCが0/0と報告すること、新Rが反復時のstruct copyで上書きされること、4回目後のmodel reset、erasureでnoise/ω0 modelへの変更、ID255でvoice反復、高Rでもtoneでないvoiceを継続、valid tone中にspeech stateを保持しtone phaseを進めること、である。一次で要求されるものと相違する箇所を識別した。ID64の整数周期だけではphase保持を検証できないため、ID65とvoice復帰でも確認した。最初のsilence探索入力のbit指定を修正し、正しいb0=124はINFO49 `f0 00 00 00 04 00 00`として再測定した。探索上の誤指定をsilenceの結果へ使わない (DEC-133)。

HR-PUBLIC-ALLFRAMES-v1はS01/S28の必須処理を保ち、未指定自由度に出典/導出/設計選択を付けたPC参照契約。本書§12.7のモデル保持・欠落R保持・comfort seed1・tone nominal16bit校正/half dual/整数phase/保護copy1優先を固定した。これらの選択は新たに確認できた標準内部値という事実ではない。形式不正をエラーにする処理も含め、全eventの結果を定義し、公式意味/製品適合/独立実装の検証は別に残す (DEC-134..139)。

S50のgeneratorとS49のgenerator選択/seed1を参考にしつつ、S01の小振幅区間へ写像する。sourceコードをそのまま移植せず、公開algorithmの式とstate契約を記述した。toneのnominal32768 anchorもS29の0dB/PCM16基準とS01最大正弦入力を根拠にする出力規約として選択した。正確なDVSI peak・標準のdual/phase/tieが見つかったとは表記しない。

## 1.15 米国の期限調整と日本の拒絶査定の追加調査（2026-10-09）

| ID | 資料 / 公開場所 | 取得範囲・階層 | 使用範囲 |
|---|---|---|---|
| S52 | [USPTO MPEP §2701 Patent Term](https://www.uspto.gov/web/offices/pac/mpep/s2701.html)、[USPTO Managing a patent](https://www.uspto.gov/patents/basics/manage) | Tier1機関の制度説明、20年の起算・terminal disclaimer・PTA説明 | S02の期限計算の制度背景。個別案件の現在の登録簿確認ではない |
| S53 | [INPIT 拒絶査定不服審判のFAQ](https://faq.inpit.go.jp/FAQ/2024/01/000212.html) | Tier1機関の制度説明、提出期間等 | 拒絶査定とその確定を区別する根拠。S20の審判有無・確定日を証明する資料ではない |

S02のGoogle Patents Info/Timeline/Legal Events、登録公報PDFの先頭2ページの抽出本文、S20のInfo/Legal Eventsを再読した。詳細は§2.1。今回の追補は法的記録の調査であり、codecの復元profile/実行規則は変更しない。

## 2. 特許の国・番号・日付・観察status

番号/dateは公報・公開書誌を参照。期限/statusはGoogle Patents表示の記録であり、すべてUNVERIFIED。Expired - Fee RelatedとExpired - Lifetimeを同じ根拠で「期間満了」と訳さない。登録公報の発行日を下表のgrant pubと記す。

| Source / 国 | 出願公開番号 / 登録番号 | 優先日 | 出願日 | grant pubまたは公開日 | 表示期限（種別） | 表示legal status |
|---|---|---|---|---|---|---|
| S02 US | US20050278169A1 / US8359197B2 | 2003-04-01 | 2003-04-01 | 2013-01-22 | 2028-05-20 adjusted | Active |
| S10 US | 出願公開番号未確認 / US6199037B1 | 1997-12-04 | 1997-12-04 | 2001-03-06 | 2017-12-04 anticipated | Expired - Lifetime |
| S11 US | US20030097260A1 / US6912495B2 | 2001-11-20 | 2001-11-20 | 2005-06-28 | 2023-11-28 adjusted | Expired - Lifetime |
| S12 US | US20040093206A1 / US7970606B2 | 2002-11-13 | 2002-11-13 | 2011-06-28 | 2025-09-08 adjusted | Expired - Lifetime |
| S13 US | US20110257965A1 / US8315860B2 | 2002-11-13 | 2011-06-27 | 2012-11-20 | 2022-11-13 anticipated | Expired - Fee Related |
| S14 US | US20080154614A1 / US8036886B2 | 2006-12-22 | 2006-12-22 | 2011-10-11 | 2029-10-02 adjusted | Active |
| S15 US | US20120089391A1 / US8433562B2 | 2006-12-22 | 2011-10-07 | 2013-04-30 | 2026-12-22 anticipated | Active |
| S16 US | US20100088089A1 / US8200497B2 | 2002-01-16 | 2009-08-21 | 2012-06-12 | 2022-01-16 anticipated | Expired - Fee Related |
| S17 US | US20130144613A1 / US8595002B2 | 2003-04-01 | 2013-01-18 | 2013-11-26 | 2023-04-01 anticipated | Expired - Fee Related |
| S18 JP | JPH11249699A / JP4101957B2 | 1997-12-04 | 1998-12-03 | 2008-06-18 | 2018-12-03 anticipated | Expired - Lifetime |
| S19 JP | JP2004287397A / JP4166673B2 | 2002-11-13 | 2003-11-13 | 2008-10-15 | 2023-11-13 anticipated | Expired - Lifetime |
| S20 JP | JP2004310088A、A5 / 特願2004-101889 / 登録番号UNKNOWN | 2003-04-01 | 2004-03-31 | 公開2004-11-04 | UNKNOWN | Pending表示とA02拒絶査定（効力日2010-07-02）が不整合。確定/後続経過UNVERIFIED（§2.1） |
| S21 JP | JP2017201837A / JP6431578B2 | 表示2017-08-03 | 2017-08-03 | 2018-11-28 | 2033-09-26 anticipated | Active |
| S22 US | US20250118309A1 / US12462814B2 | 2023-10-06 | 2023-10-06 | 2025-11-04 | 2044-05-07 adjusted | Active |
| S23/S35 US | US20250336405A1 / US12694884との登録報告（kind未確認） | 2024-04-24 | 2024-04-24 | 公開2025-10-30、登録報告2026-07-28 | UNKNOWN | S23表示PendingとS35登録報告が不一致、実態UNVERIFIED |
| S26 US | 出願公開番号未確認 / US11715477B1 | 2022-04-08 | 2022-04-08 | 2023-08-01 | 2042-04-08 anticipated | Active |
| S27 US | US20230326473A1 / US12451151B2 | 2022-04-08 | 2022-04-08 | 2025-10-21 | 2042-06-14 adjusted | Active |
| S32 US | US20040153316A1 / US7634399B2 | 2003-01-30 | 2003-01-30 | 2009-12-15 | 2025-11-07 adjusted | Expired - Lifetime |
| S40 US | US20230043682A1 / grant11990144へのリンク（kind未取得） | UNKNOWN | 2021-07-28 | 公開2023-02-09、登録日未取得 | UNKNOWN | 公的登録簿のstatus未確認 |
| S42 WO/PCT | WO2021142198A1 / PCT/US2021/012608 | 2020-01-08 | 2021-01-08 | 公開2021-07-15 | 2022-07-08 anticipated（PCT表示） | Ceased表示、国別familyの消滅を意味しない |
| S43 EP | EP1748425A2/A3 / EP1748425B1 | 2003-04-01 | 表示2004-03-26（登録簿未照合） | 登録公報2009-06-03 | 2024-03-26 anticipated | Expired - Lifetime表示、国別有効性未判断 |

S21の表示優先日と期限には早期parentを示唆する差があるが、familyの実体を未検証のまま日付を補正していない。family/継続の位置づけはS12↔S13、S14↔S15、S02↔S17を確認対象とした。family中の全請求項・存続地域の網羅確認ではない。S40の書誌はgrant11990144へリンクするが、登録本文/kind/日付/権利状態は今回取得できていない。技術照合は取得済みの出願公開本文に限定する。

S23は後発のP25 Full-Rate K=3..12/同期bit/voicing confidenceを中心とする改善。Half-Rateへの適用可能性という一般説明をε4やmixed帯域の正式訂正に使わない。S35の登録報告は追加の公的照合課題であり、Pending/Activeを本書が法的に確定するものではない。

## 2.1 S02米国の調整後期限とS20日本の拒絶査定（2026-10-09確認）

| 対象 | 確認した記録 | 根拠位置 / 信頼度 |
|---|---|---|
| S02 US8359197B2 / 米国出願10/402,938 | Google PatentsはActive、Adjusted expirationは2028-05-20。既存記載を再確認 | [Info/Timeline](https://patents.google.com/patent/US8359197B2/en)。表示の観察はOBSERVED、現在の法的存続は公的登録簿未照合でUNVERIFIED |
| S02 期限調整の一次根拠 | 登録公報の表紙(*) Noticeに35 U.S.C. 154(b)による1876日の延長/調整を記載 | [登録公報PDF](https://patentimages.storage.googleapis.com/f9/e9/ed/9b8caab62a713c/US8359197.pdf) PDF1ページ。公報記載CONFIRMED |
| S20 特願2004-101889 / 特開2004-310088 | Legal EventsのA02は拒絶査定。イベント日付2010-07-05、効力日2010-07-02 | [Legal Events](https://patents.google.com/patent/JP2004310088A/ja#legalEvents)。集約経過の観察OBSERVED、査定原本/確定状況UNVERIFIED |

**米国の期限:** S52の制度説明とS02の出願日2003-04-01・公報の1876日調整を用いると、`2003-04-01 + 20年 = 2023-04-01; 2023-04-01 + 1876日 = 2028-05-20`となる（算術DERIVED）。Google Patents表示と整合し、「2003年から20年経過したため満了」とは扱えない。公報注記はdisclaimerの留保付きであり、現時点のPTA再決定・terminal disclaimer・維持年金等をすべて検証した計算ではない。

**日本の経過:** S20のA131拒絶理由通知はイベント日付2009-12-15・効力日2009-12-14、A02拒絶査定はイベント日付2010-07-05・効力日2010-07-02。7月5日を効力日と取り違えない。S02公報PDF2ページのOther Publicationsにも、同じ日本出願の2010-07-02発送のOffice Action（英訳のみ）を引用する。ただし、この引用だけでは査定内容・拒絶理由・確定を証明できない。

S20のInfo/Timelineは依然Pendingを表示し、拒絶査定の経過と不整合である。表示された最後のイベントがA02であることを、以後の審判・登録・分割が存在しない証明にしない。S53は不服審判と拒絶査定の確定を区別するため、今回の記録は**「日本の対応出願に拒絶査定記録あり、確定・後続経過は未確認」**とする。日本の拒絶査定から米国S02の消滅や日本でのAMBE全関連権利の不存在を推論しない。

**取得できなかった範囲:** [USPTO Patent Centerの当該出願](https://patentcenter.uspto.gov/applications/10402938)はWeb取得で本文を得られず、[J-PlatPatの当該公開公報入口](https://www.j-platpat.inpit.go.jp/c1801/PU/JP-2004-310088/11/ja)は取得エラーだった。S02の現在の公式status/年金台帳、S20の査定原本・拒絶理由・送達日・審判請求/審決・確定日・後続出願の網羅照合は未完了。これらはU-015に保持する。今回の確認日はページ表示/抽出本文の閲覧日であり、集約元のデータ更新日ではない。

## 3. 後発技術との重なりの調査結果

| 本書の処理 | 関連開示 | 調査で分かったこと | 残ること |
|---|---|---|---|
| binary MBE/スペクトル/quantization | S02、S10..S17、S26 | 旧来modelと後発のpulsed/重み改善に別開示がある | 独立実装が各claimに該当するかはUNKNOWN |
| Golayとdependent PN | S01、S22 | S22は連動コードの候補距離を使う改善を開示 | 標準の単純Golay復号を含む範囲かはclaim chart未実施 |
| V/UV / error smoothing | S01、S23 | 後発のhistory/confidenceによるpattern修正あり | AMBE+2-AdV実製品との対応はUNKNOWN |
| tone bitstream detection | S01、S27 | 後発のtone候補を閾値で認定する改善あり | 本書のcopy不一致/tieをそれで解決する正当性はUNKNOWN |

技術の重なりがあること、特定製品が使うこと、請求項で保護されることを区別した。原特許が満了していても後発特許を自動的に除外しない。本書は後発改善をnormative codecへ取り込まず、公開標準と区別する。

## 4. 取得監査・再取得

公式公開endpointと公報に限定して取得した。DVSI SDK、source、firmware、private portal、逆解析されたDVSI実装は利用していない。S01は公式landingの添付から取得し、PDF文字抽出と必要ページの画像を照合した。PDFには転載制限とmember watermarkがあり、**原本PDF・全抽出テキスト・ページ画像を成果物へ添付しない**。成果物は独自の日本語説明、数式/数値の技術事項、source位置を記す。

2026-10-05〜06取得PDFのSHA-256（再取得時の版識別。hash違いは内容差の調査が必要）:

| source / file | SHA-256 |
|---|---|
| S01 TIA_102_BABA_A.pdf | 1af95db9d70681fc6bba79713d1e725daa5c00790caa6db6a01cd0e503f91cc8 |
| S02 US8359197.pdf | 25509def089a04269214bd4f0de8f08a9fa95a8113f04ea85893ca09f062b66e |
| S03 AMBE_3000F_manual.pdf | 24f66449d79c8f5e5b5f9dc11032fa8808bb63ed1082764dc323d5d11b0f53f1 |
| S06 ARIB_STD_T98_2_0_sample.pdf | 06d84d4188bb9bd01a58f6f9954615a618a7953fb574715659631c9b2179ae3d |
| S07 CML_FI3.pdf | 67009bf19941e7fb8a8ce052fef3af7f51f0d83e414c475e39d77ec7b88691bc |
| S28 TIA_BABA_1.pdf | 2dd62a06fbb4b2a941aacc4247ff4f877fe98a2767c4921911160a3e4858e572 |
| S29 TIA_BABA_2003.pdf | e74424f93a71f04170f4acaddb40dc57f3f5951c7c8db3a5c6ca8690ac6d1f07 |
| S30 TIA_DRAFT_105.pdf | 92e7a77340f5bb54df667534fb5c36e85130344bea75192cb9eff4ce7615f44d |
| S36 NASA 19890018520.pdf | 5fbdd89f0301adaf72998dac10de2bd553224565f684a5280ef5968b2395ef33 |
| S44 AMBE-3000R_manual.pdf | 1685d3af9acbb31d4823232abaa1d9231fed1f96e575ff45476001bb527683ec |
| S45 AMBE-4020_manual.pdf | 2cffb697ad2947be04953435374ccb914abf45e2a26d2f4b455c0d7020847a24 |
| S46 USB-3000_Manual.pdf | 560621dbd5b071e4220043c42f2ba64ebb1ae925f8220e5ff5680a87abcab1d5 |

復号表の数値はS01から取得し、third-party sourceで埋めていない。S01のpitch/VUV/HOC/interleave等の不整合は画像でも確認し、判明した印刷事実と意図の解釈を分離した。公式errataを検索したが、2014年版の公開訂正文は確認できなかったが、版0.3では旧公式規格S28/S29に該当の明示定義を発見した。「訂正文が存在しない」とは断定しない。再現に必要な次の資料はUNRESOLVEDに記録する。

