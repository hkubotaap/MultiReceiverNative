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
// The recording tool's small tables (key_tool.py: load_config / save_config, the CSM, user and maker alias CSVs, manual_keys.csv bindings): read the way the Python reads them
// (csv.reader, utf-8-sig) and written byte for byte as it writes them. tests/test_keytool_tables_native.py.
#pragma once
#include <cstdint>
#include <map>
#include <string>
#include <tuple>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace keytool {

nlohmann::ordered_json load_config(const std::string& data_dir);                    // {} when missing or broken
void save_config(const std::string& data_dir, const nlohmann::ordered_json& config);   // json.dump(indent=2, ensure_ascii=False)

using CsmAlias = std::map<std::string, std::string>;
using NumberAlias = std::map<long long, std::string>;
CsmAlias load_csm_alias(const std::string& data_dir);
void save_csm_alias(const std::string& data_dir, const CsmAlias& mapping);
NumberAlias load_user_alias(const std::string& data_dir);     // user code -> alias
void save_user_alias(const std::string& data_dir, const NumberAlias& mapping);
NumberAlias load_maker_codes(const std::string& data_dir);    // maker number -> name
void save_maker_codes(const std::string& data_dir, const NumberAlias& mapping);

struct Binding { std::string kind; std::string csm; long long number = 0; int key = 0; };   // kind "csm" (csm) / "user", "freq" (number)
std::vector<Binding> load_key_bindings(const std::string& data_dir);
struct ManualKeys { std::map<std::string, int> by_csm; std::map<long long, int> by_freq, by_user; };
ManualKeys load_manual_keys_full(const std::string& data_dir);
// replaces the binding of kind/value in manual_keys.csv (key <= 0 removes it), keeping comments, the header and the other kinds
void set_key_binding(const std::string& data_dir, const std::string& kind, const std::string& value, long long key);

// csv.reader over the text (no BOM): rows of fields; an empty line is an empty row
std::vector<std::vector<std::string>> csv_rows(const std::string& text);
std::string csv_line(const std::vector<std::string>& fields);   // csv.writer, QUOTE_MINIMAL, "\r\n"

}  // namespace keytool
}  // namespace t98
