# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from core.pipeline import child_job,native_service

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows service Job Objects')


def test_native_abi_and_failed_assignment_never_falls_back():
    assert native_service.library().native_service_abi()==1
    with patch.object(native_service,'assign_handle',lambda handle:False),patch.object(child_job,'_create_job',side_effect=AssertionError('assignment replay')):
        assert child_job.assign(SimpleNamespace(_handle=123)) is False
    assert child_job.assign(SimpleNamespace()) is False


def test_old_distribution_uses_legacy_job_adapter():
    calls=[]
    kernel=SimpleNamespace(AssignProcessToJobObject=lambda job,handle:calls.append((job,handle)) or True)
    with patch.object(native_service,'library',lambda:None),patch.object(child_job,'_job',None),patch.object(child_job,'_create_job',lambda:(kernel,111)):
        assert child_job.assign(SimpleNamespace(_handle=222))
    assert calls==[(111,222)]


def test_legacy_fallback_keeps_real_process_tree_semantics(tmp_path):
    import test_child_job as legacy
    script=legacy.PARENT.replace('folder = sys.argv[2]',
        'from core.pipeline import native_service\nnative_service.library = lambda: None\nfolder = sys.argv[2]')
    with patch.object(legacy,'PARENT',script):
        legacy.test_killing_the_parent_ends_assigned_services_and_their_children_only(tmp_path)
