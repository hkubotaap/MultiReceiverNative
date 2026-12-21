/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_PCM_TEST_DRIVER_H
#define T98_PCM_TEST_DRIVER_H
MMRESULT test_open(LPHWAVEOUT,UINT,LPCWAVEFORMATEX,DWORD_PTR,DWORD_PTR,DWORD);
MMRESULT test_close(HWAVEOUT);
MMRESULT test_reset(HWAVEOUT);
MMRESULT test_prepare(HWAVEOUT,LPWAVEHDR,UINT);
MMRESULT test_unprepare(HWAVEOUT,LPWAVEHDR,UINT);
MMRESULT test_write(HWAVEOUT,LPWAVEHDR,UINT);
MMRESULT test_pause(HWAVEOUT);
MMRESULT test_restart(HWAVEOUT);
MMRESULT test_position(HWAVEOUT,LPMMTIME,UINT);
#define waveOutOpen test_open
#define waveOutClose test_close
#define waveOutReset test_reset
#define waveOutPrepareHeader test_prepare
#define waveOutUnprepareHeader test_unprepare
#define waveOutWrite test_write
#define waveOutPause test_pause
#define waveOutRestart test_restart
#define waveOutGetPosition test_position
#endif
