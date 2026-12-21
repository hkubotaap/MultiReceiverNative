# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.rf import device_calibration as calibration
from core.rf.backend_config import SdrConfig, load_config_file


class DeviceCalibrationTest(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.store = Path(self._directory.name) / "device_calibration.json"
        self._saved_env = os.environ.get(calibration.STORE_ENV)
        os.environ[calibration.STORE_ENV] = str(self.store)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self._saved_env is None:
            os.environ.pop(calibration.STORE_ENV, None)
        else:
            os.environ[calibration.STORE_ENV] = self._saved_env

    def _profile(self, device_args, offset=None):
        lines = ['[sdr]', 'driver = "rtlsdr"', 'center_freq = 351331250']
        if device_args:
            lines.append(f'device_args = "{device_args}"')
        if offset is not None:
            lines.append(f'freq_err_offset = {offset}')
        path = Path(self._directory.name) / "profile.toml"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_serial_is_read_from_device_args(self):
        self.assertEqual(calibration.device_serial("serial=0001,index=1"), "0001")
        self.assertEqual(calibration.device_serial("index=1"), "")
        self.assertEqual(calibration.device_serial(""), "")

    def test_each_unit_keeps_its_own_value(self):
        calibration.save_ppm("rtlsdr", "A", 4.0)
        calibration.save_ppm("rtlsdr", "B", -1.5)
        calibration.save_ppm("hackrf", "A", 9.0)
        self.assertEqual(calibration.lookup_ppm("rtlsdr", "A"), 4.0)
        self.assertEqual(calibration.lookup_ppm("rtlsdr", "B"), -1.5)
        self.assertEqual(calibration.lookup_ppm("hackrf", "A"), 9.0)
        self.assertIsNone(calibration.lookup_ppm("rtlsdr", "C"))

    def test_no_serial_is_not_saved(self):
        self.assertFalse(calibration.save_ppm("rtlsdr", "", 4.0))
        self.assertFalse(self.store.exists())
        self.assertIsNone(calibration.lookup_ppm("rtlsdr", ""))

    def test_none_forgets_the_unit(self):
        calibration.save_ppm("rtlsdr", "A", 4.0)
        calibration.save_ppm("rtlsdr", "A", None)
        self.assertIsNone(calibration.lookup_ppm("rtlsdr", "A"))

    def test_damaged_store_reads_as_empty(self):
        self.store.write_text("{not json", encoding="utf-8")
        self.assertIsNone(calibration.lookup_ppm("rtlsdr", "A"))
        self.assertTrue(calibration.save_ppm("rtlsdr", "A", 1.0))
        self.assertEqual(calibration.lookup_ppm("rtlsdr", "A"), 1.0)

    def test_value_is_kept_in_ppm_and_follows_the_profile_frequency(self):
        at_351 = SdrConfig(driver="rtlsdr", center_freq=351_331_250.0, device_args="serial=A")
        calibration.save_offset_hz(at_351, 1490.0)
        at_142 = SdrConfig(driver="rtlsdr", center_freq=142_934_375.0, device_args="serial=A")
        self.assertAlmostEqual(calibration.saved_offset_hz(at_351), 1490.0, places=2)
        self.assertAlmostEqual(calibration.saved_offset_hz(at_142), 1490.0 * 142_934_375.0 / 351_331_250.0, places=2)

    def test_profile_with_a_serial_uses_the_saved_value(self):
        calibration.save_offset_hz(SdrConfig(driver="rtlsdr", center_freq=351_331_250.0, device_args="serial=A"), 1200.0)
        config = load_config_file(self._profile("serial=A", offset=-340))
        self.assertAlmostEqual(config.sdr.freq_err_offset, 1200.0, places=2)

    def test_changing_the_serial_switches_the_value(self):
        sdr = SdrConfig(driver="rtlsdr", center_freq=351_331_250.0)
        calibration.save_offset_hz(SdrConfig(**{**sdr.__dict__, "device_args": "serial=A"}), 1200.0)
        calibration.save_offset_hz(SdrConfig(**{**sdr.__dict__, "device_args": "serial=B"}), -300.0)
        self.assertAlmostEqual(load_config_file(self._profile("serial=A")).sdr.freq_err_offset, 1200.0, places=2)
        self.assertAlmostEqual(load_config_file(self._profile("serial=B")).sdr.freq_err_offset, -300.0, places=2)

    def test_unit_without_a_saved_value_keeps_the_profile_value(self):
        self.assertEqual(load_config_file(self._profile("serial=NEW", offset=555)).sdr.freq_err_offset, 555)

    def test_profile_without_a_serial_is_unchanged(self):
        calibration.save_ppm("rtlsdr", "A", 4.0)
        self.assertEqual(load_config_file(self._profile("", offset=555)).sdr.freq_err_offset, 555)


if __name__ == "__main__":
    unittest.main()
