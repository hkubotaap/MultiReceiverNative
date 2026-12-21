# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""通話の区切り: 制御情報の変化は、続けて確かめてから採用する.

録音(core/audio/recordings.py)と音声サービスは、同じ ch で秘話／平文・コーデック・UC が変わったら
別の通話として区切る。ところが SACCH の CRC は 6 ビットしかなく、壊れたフレームの約 1/64 が偶然合格する。
その 1 フレームの呼出状態が誤って読まれると、1 つの送信が 2 つの録音に分かれていた(2026-11-12〜13 の
実データ: 同じ CSM の分割 739 件のうち 254 件は録音どうしの空白が 2 秒未満。途中で秘話／平文が
食い違うフレームを含む録音は 15,587 件中 0 件 = 1 フレームでも変われば必ず区切られていた)。

ChangeConfirm は、今の値と違う同じ値が REQUIRED 回続けて観測されたときだけ「変わった」と答える。
値の分からない観測(CRC 不合格など: None)は数えも打ち消しもしない。今の値と同じ観測は打ち消す。
"""

REQUIRED = 2


class ChangeConfirm:
    def __init__(self, required=REQUIRED):
        self.required = int(required)
        self._pending = {}   # key -> (新しい値, 続けて観測した回数)

    def observe(self, key, current, value):
        """current: 今採用している値(None = まだ無い)、value: 今回の観測(None = 情報なし)。
        value が current と違い、同じ value が required 回続いたら True(そこで変化を確定し、保留を消す)。"""
        if value is None:
            return False
        if current is None or value == current:
            self._pending.pop(key, None)
            return False
        pending = self._pending.get(key)
        count = pending[1] + 1 if pending is not None and pending[0] == value else 1
        if count >= self.required:
            self._pending.pop(key, None)
            return True
        self._pending[key] = (value, count)
        return False

    def deviating(self, key):
        """今の値と違う観測を、まだ確かめている途中。"""
        return key in self._pending

    def reset(self, *prefix):
        """key が prefix で始まる保留を捨てる(通話が区切られたとき)。"""
        n = len(prefix)
        for key in [k for k in self._pending if (k[:n] if isinstance(k, tuple) else (k,)) == prefix]:
            del self._pending[key]


def trusted_user_code(quality, trusted):
    """CRC の通った制御フレームの UC、それ以外は None。"""
    if not trusted:
        return None
    user = ((quality or {}).get("sacch") or {}).get("UserCode")
    return user if type(user) is int else None
