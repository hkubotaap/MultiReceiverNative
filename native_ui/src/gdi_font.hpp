/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
struct ImFont;

// Adds a font whose glyphs Windows GDI rasterizes, with the font's own hinting and grayscale
// anti-aliasing, as Qt 5's Windows font engine draws its application font. stb_truetype draws
// unhinted outlines, which makes MS UI Gothic look heavier and blurrier than in the Qt window.
ImFont* add_gdi_font(const wchar_t* face,float size_pixels);
