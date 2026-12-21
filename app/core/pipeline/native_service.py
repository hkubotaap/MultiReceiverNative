# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Optional native service-lifetime adapter; assigns only explicitly passed handles."""
import ctypes as ct
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path


@lru_cache(maxsize=1)
def library():
    folder=Path(__file__).parents[1]/'audio'/'native';manifest=folder/'native_service.json'
    if os.name!='nt' or not manifest.is_file():return None
    data=json.loads(manifest.read_text(encoding='utf-8'));name=data['library']
    if data.get('abi')!=1 or Path(name).name!=name or Path(name).suffix.lower()!='.dll':
        raise ValueError('Invalid native service manifest')
    path=folder/name
    if hashlib.sha256(path.read_bytes()).hexdigest()!=data['sha256']:raise ValueError('Native service hash mismatch')
    dll=ct.CDLL(str(path));dll.native_service_abi.argtypes=[];dll.native_service_abi.restype=ct.c_uint32
    if dll.native_service_abi()!=1:raise ValueError('Unsupported native service ABI')
    dll.native_service_job_assign.argtypes=[ct.c_void_p];dll.native_service_job_assign.restype=ct.c_int
    return dll


def assign_handle(handle):
    dll=library()
    if dll is None:return None
    return bool(dll.native_service_job_assign(int(handle)))
