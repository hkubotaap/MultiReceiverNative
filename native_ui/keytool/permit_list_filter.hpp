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
#pragma once
#include <array>
#include <sstream>
#include <string>
#include <utility>

namespace t98::keytool {

inline std::string permit_search_text(std::string text) {
    for (auto& c : text) if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    for (std::size_t pos = 0; (pos = text.find("　", pos)) != std::string::npos;) text.replace(pos, std::string("　").size(), " ");
    return text;
}

// Display columns: CSM, alias, UC, key, channel, privacy, note, count, last, registered.
inline bool permit_list_matches(const std::array<std::string, 10>& cells, const std::string& search,
                                int column, int secret, int alias) {
    if (secret && cells[5] != (secret == 1 ? "ON" : secret == 2 ? "OFF" : "任意")) return false;
    if ((alias == 1 && cells[1].empty()) || (alias == 2 && !cells[1].empty())) return false;
    std::string haystack;
    if (column >= 0 && column < static_cast<int>(cells.size())) haystack = cells[static_cast<std::size_t>(column)];
    else for (const auto& cell : cells) haystack += cell + '\n';
    haystack = permit_search_text(std::move(haystack));
    std::istringstream words(permit_search_text(search));
    std::string word;
    while (words >> word) if (haystack.find(word) == std::string::npos) return false;
    return true;
}

}  // namespace t98::keytool
