/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
 * Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
 * Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
// A TOML reader for the receiver's profiles and presets (the C++ twin of tomllib.loads for what they use): comments, tables
// and dotted table names, bare and quoted keys, basic / literal / multi-line strings, integers (underscores, 0x / 0o / 0b),
// floats (inf, nan, exponents), booleans, arrays, inline tables. Dates and times are not read (an error). The result is JSON.
// Duplicate keys and tables, a key redefining a table and the like are errors, as in tomllib. tests/test_controller_toml.py
// compares it with tomllib on the repository's profiles and on generated documents.
#pragma once
#include <string>

#include "json.hpp"

namespace t98 {

// true and the document in *out; false with a reason in *error
bool parse_toml(const std::string& text, nlohmann::json& out, std::string* error = nullptr);

}  // namespace t98
