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
#include "toml.hpp"

#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <set>
#include <stdexcept>

namespace t98 {
using nlohmann::json;

namespace {

struct Error : std::runtime_error { using std::runtime_error::runtime_error; };

class Parser {
public:
    explicit Parser(const std::string& text) : s_(text) {}

    json parse() {
        json root = json::object();
        json* current = &root;
        std::vector<std::string> current_path;
        std::set<std::string> defined_tables;   // tables created by a [header]
        std::set<std::string> implicit;         // tables created as the parents of a dotted header or key
        while (true) {
            skip_blank_lines();
            if (eof()) break;
            if (peek() == '[') {
                const bool array = s_.compare(i_, 2, "[[") == 0;
                i_ += array ? 2 : 1;
                std::vector<std::string> path = key_path(array ? "]]" : "]");
                expect(array ? "]]" : "]");
                end_of_line();
                if (array) throw Error("arrays of tables are not supported");
                const std::string name = join(path);
                if (defined_tables.count(name)) throw Error("table defined twice: " + name);
                if (dotted_.count(name)) throw Error("table already defined by a dotted key: " + name);
                json* table = &root;
                std::string walked;
                for (std::size_t k = 0; k < path.size(); ++k) {
                    walked += (k ? "." : "") + path[k];
                    const bool last = k + 1 == path.size();
                    auto found = table->find(path[k]);
                    if (found == table->end()) {
                        (*table)[path[k]] = json::object();
                        if (!last) implicit.insert(walked);
                    } else if (!found->is_object()) {
                        throw Error("key redefined as a table: " + walked);
                    }
                    if (frozen_.count(walked)) throw Error("cannot extend an inline table: " + walked);
                    table = &(*table)[path[k]];
                }
                defined_tables.insert(name);
                implicit.erase(name);
                current = table;
                current_path = path;
                continue;
            }
            // key/value pair
            std::vector<std::string> path = key_path("=");
            skip_spaces();
            expect("=");
            skip_spaces();
            const bool inline_table = peek() == '{';
            json value = parse_value();
            end_of_line();
            json* table = current;
            std::string walked = join(current_path);
            for (std::size_t k = 0; k + 1 < path.size(); ++k) {
                walked += (walked.empty() ? "" : ".") + path[k];
                if (defined_tables.count(walked)) throw Error("cannot extend a defined table: " + walked);
                dotted_.insert(walked);
                auto found = table->find(path[k]);
                if (found == table->end()) (*table)[path[k]] = json::object();
                else if (!found->is_object()) throw Error("key is not a table: " + walked);
                if (frozen_.count(walked)) throw Error("cannot extend an inline table: " + walked);
                table = &(*table)[path[k]];
            }
            if (table->contains(path.back())) throw Error("duplicate key: " + path.back());
            (*table)[path.back()] = std::move(value);
            if (inline_table) frozen_.insert(walked + (walked.empty() ? "" : ".") + path.back());   // inline tables cannot be extended
        }
        return root;
    }

private:
    const std::string& s_;
    std::size_t i_ = 0;
    std::set<std::string> frozen_;   // inline tables cannot be extended
    std::set<std::string> dotted_;   // tables created by a dotted key: a [header] cannot redefine them

    bool eof() const { return i_ >= s_.size(); }
    char peek() const { return i_ < s_.size() ? s_[i_] : '\0'; }
    static std::string join(const std::vector<std::string>& path) {
        std::string out;
        for (const auto& p : path) out += (out.empty() ? "" : ".") + p;
        return out;
    }
    void expect(const char* text) {
        const std::size_t n = std::strlen(text);
        if (s_.compare(i_, n, text) != 0) throw Error(std::string("expected ") + text);
        i_ += n;
    }
    void skip_spaces() { while (i_ < s_.size() && (s_[i_] == ' ' || s_[i_] == '\t')) ++i_; }
    void skip_comment() { if (peek() == '#') while (i_ < s_.size() && s_[i_] != '\n') ++i_; }
    void skip_blank_lines() {
        for (;;) {
            skip_spaces();
            skip_comment();
            if (peek() == '\r' && i_ + 1 < s_.size() && s_[i_ + 1] == '\n') { i_ += 2; continue; }
            if (peek() == '\n') { ++i_; continue; }
            break;
        }
    }
    void end_of_line() {
        skip_spaces();
        skip_comment();
        if (eof()) return;
        if (peek() == '\r' && i_ + 1 < s_.size() && s_[i_ + 1] == '\n') { i_ += 2; return; }
        if (peek() == '\n') { ++i_; return; }
        throw Error("unexpected text after a value");
    }

    static bool bare_char(char c) { return std::isalnum(static_cast<unsigned char>(c)) || c == '_' || c == '-'; }

    std::string parse_key_part() {
        skip_spaces();
        if (peek() == '"') return parse_basic_string();
        if (peek() == '\'') return parse_literal_string();
        const std::size_t start = i_;
        while (i_ < s_.size() && bare_char(s_[i_])) ++i_;
        if (i_ == start) throw Error("empty key");
        return s_.substr(start, i_ - start);
    }

    std::vector<std::string> key_path(const char* stop) {
        std::vector<std::string> path{parse_key_part()};
        for (;;) {
            skip_spaces();
            if (peek() == '.') { ++i_; path.push_back(parse_key_part()); continue; }
            break;
        }
        (void)stop;
        return path;
    }

    static void append_utf8(std::string& out, unsigned long cp) {
        if (cp < 0x80) out += static_cast<char>(cp);
        else if (cp < 0x800) { out += static_cast<char>(0xC0 | (cp >> 6)); out += static_cast<char>(0x80 | (cp & 0x3F)); }
        else if (cp < 0x10000) { out += static_cast<char>(0xE0 | (cp >> 12)); out += static_cast<char>(0x80 | ((cp >> 6) & 0x3F)); out += static_cast<char>(0x80 | (cp & 0x3F)); }
        else { out += static_cast<char>(0xF0 | (cp >> 18)); out += static_cast<char>(0x80 | ((cp >> 12) & 0x3F)); out += static_cast<char>(0x80 | ((cp >> 6) & 0x3F)); out += static_cast<char>(0x80 | (cp & 0x3F)); }
    }

    std::string parse_escape() {   // after the backslash
        const char c = s_[i_++];
        std::string out;
        switch (c) {
        case 'b': return "\b";
        case 't': return "\t";
        case 'n': return "\n";
        case 'f': return "\f";
        case 'r': return "\r";
        case '"': return "\"";
        case '\\': return "\\";
        case 'u': case 'U': {
            const int digits = c == 'u' ? 4 : 8;
            unsigned long cp = 0;
            for (int k = 0; k < digits; ++k) {
                if (i_ >= s_.size() || !std::isxdigit(static_cast<unsigned char>(s_[i_]))) throw Error("bad unicode escape");
                cp = cp * 16 + static_cast<unsigned long>(std::stoi(std::string(1, s_[i_++]), nullptr, 16));
            }
            if ((cp >= 0xD800 && cp <= 0xDFFF) || cp > 0x10FFFF) throw Error("bad unicode scalar");
            append_utf8(out, cp);
            return out;
        }
        default: throw Error("bad escape");
        }
    }

    std::string parse_basic_string() {
        if (s_.compare(i_, 3, "\"\"\"") == 0) {   // multi-line
            i_ += 3;
            if (peek() == '\r' && i_ + 1 < s_.size() && s_[i_ + 1] == '\n') i_ += 2;
            else if (peek() == '\n') ++i_;
            std::string out;
            for (;;) {
                if (eof()) throw Error("unterminated string");
                if (s_.compare(i_, 3, "\"\"\"") == 0) {
                    std::size_t extra = 0;
                    while (s_[i_ + 3 + extra] == '"' && extra < 2) ++extra;
                    out.append(extra, '"');
                    i_ += 3 + extra;
                    return out;
                }
                if (s_[i_] == '\\') {
                    ++i_;
                    if (peek() == '\n' || peek() == '\r' || peek() == ' ' || peek() == '\t') {   // line-ending backslash
                        while (i_ < s_.size() && std::isspace(static_cast<unsigned char>(s_[i_]))) ++i_;
                        continue;
                    }
                    out += parse_escape();
                    continue;
                }
                out += s_[i_++];
            }
        }
        ++i_;   // the opening quote
        std::string out;
        for (;;) {
            if (eof() || s_[i_] == '\n') throw Error("unterminated string");
            const char c = s_[i_++];
            if (c == '"') return out;
            if (c == '\\') { out += parse_escape(); continue; }
            if (static_cast<unsigned char>(c) < 0x20 && c != '\t') throw Error("control character in a string");
            out += c;
        }
    }

    std::string parse_literal_string() {
        if (s_.compare(i_, 3, "'''") == 0) {
            i_ += 3;
            if (peek() == '\r' && i_ + 1 < s_.size() && s_[i_ + 1] == '\n') i_ += 2;
            else if (peek() == '\n') ++i_;
            std::string out;
            for (;;) {
                if (eof()) throw Error("unterminated string");
                if (s_.compare(i_, 3, "'''") == 0) {
                    std::size_t extra = 0;
                    while (s_[i_ + 3 + extra] == '\'' && extra < 2) ++extra;
                    out.append(extra, '\'');
                    i_ += 3 + extra;
                    return out;
                }
                out += s_[i_++];
            }
        }
        ++i_;
        const std::size_t start = i_;
        while (i_ < s_.size() && s_[i_] != '\'' && s_[i_] != '\n') ++i_;
        if (peek() != '\'') throw Error("unterminated string");
        std::string out = s_.substr(start, i_ - start);
        ++i_;
        return out;
    }

    json parse_value() {
        const char c = peek();
        if (c == '"') return parse_basic_string();
        if (c == '\'') return parse_literal_string();
        if (c == '[') return parse_array();
        if (c == '{') return parse_inline_table();
        return parse_scalar();
    }

    void skip_array_space() {   // whitespace, newlines and comments inside an array
        for (;;) {
            skip_spaces();
            skip_comment();
            if (peek() == '\r' || peek() == '\n') { ++i_; continue; }
            break;
        }
    }

    json parse_array() {
        ++i_;
        json out = json::array();
        for (;;) {
            skip_array_space();
            if (peek() == ']') { ++i_; return out; }
            out.push_back(parse_value());
            skip_array_space();
            if (peek() == ',') { ++i_; continue; }
            skip_array_space();
            if (peek() == ']') { ++i_; return out; }
            throw Error("bad array");
        }
    }

    json parse_inline_table() {
        ++i_;
        json out = json::object();
        skip_spaces();
        if (peek() == '}') { ++i_; return out; }
        for (;;) {
            std::vector<std::string> path = key_path("=");
            skip_spaces();
            expect("=");
            skip_spaces();
            json value = parse_value();
            json* table = &out;
            for (std::size_t k = 0; k + 1 < path.size(); ++k) {
                auto found = table->find(path[k]);
                if (found == table->end()) (*table)[path[k]] = json::object();
                else if (!found->is_object()) throw Error("key is not a table");
                table = &(*table)[path[k]];
            }
            if (table->contains(path.back())) throw Error("duplicate key in an inline table");
            (*table)[path.back()] = std::move(value);
            skip_spaces();
            if (peek() == ',') { ++i_; skip_spaces(); continue; }
            if (peek() == '}') { ++i_; return out; }
            throw Error("bad inline table");
        }
    }

    json parse_scalar() {
        const std::size_t start = i_;
        while (i_ < s_.size() && s_[i_] != ',' && s_[i_] != ']' && s_[i_] != '}' && s_[i_] != '\n' && s_[i_] != '\r' && s_[i_] != '#' &&
               s_[i_] != ' ' && s_[i_] != '\t')
            ++i_;
        const std::string token = s_.substr(start, i_ - start);
        if (token == "true") return true;
        if (token == "false") return false;
        if (token.empty()) throw Error("missing value");
        std::string t = token;
        bool negative = false;
        std::string body = t;
        if (!body.empty() && (body[0] == '+' || body[0] == '-')) { negative = body[0] == '-'; body = body.substr(1); }
        if (body == "inf") return negative ? -INFINITY : INFINITY;
        if (body == "nan") return NAN;
        // underscores are allowed between digits only
        auto strip = [&](const std::string& in, std::string& out) {
            out.clear();
            for (std::size_t k = 0; k < in.size(); ++k) {
                if (in[k] == '_') {
                    if (!(k > 0 && std::isalnum(static_cast<unsigned char>(in[k - 1])) && k + 1 < in.size() && std::isalnum(static_cast<unsigned char>(in[k + 1])))) return false;
                    continue;
                }
                out += in[k];
            }
            return true;
        };
        std::string plain;
        if (body.size() > 2 && body[0] == '0' && (body[1] == 'x' || body[1] == 'o' || body[1] == 'b') && t[0] != '+' && t[0] != '-') {
            if (!strip(body.substr(2), plain)) throw Error("bad number");
            const int base = body[1] == 'x' ? 16 : body[1] == 'o' ? 8 : 2;
            char* end = nullptr;
            const long long v = std::strtoll(plain.c_str(), &end, base);
            if (plain.empty() || *end) throw Error("bad number");
            return v;
        }
        if (!strip(body, plain)) throw Error("bad number");
        if (plain.empty() || !std::isdigit(static_cast<unsigned char>(plain[0]))) throw Error("bad value: " + token);
        const bool is_float = plain.find_first_of(".eE") != std::string::npos;
        // an integer has no leading zeros; a float's integer part neither
        std::size_t digits_end = 0;
        while (digits_end < plain.size() && std::isdigit(static_cast<unsigned char>(plain[digits_end]))) ++digits_end;
        if (digits_end > 1 && plain[0] == '0') throw Error("leading zero");
        if (!is_float) {
            if (digits_end != plain.size()) throw Error("bad integer");
            errno = 0;
            const long long v = std::strtoll(plain.c_str(), nullptr, 10);
            if (errno) throw Error("integer out of range");
            return negative ? -v : v;
        }
        // 1.5, 1e3, 1.5e-3: digits before and after a point, an exponent with digits
        std::size_t k = digits_end;
        if (k < plain.size() && plain[k] == '.') {
            ++k;
            const std::size_t frac = k;
            while (k < plain.size() && std::isdigit(static_cast<unsigned char>(plain[k]))) ++k;
            if (k == frac) throw Error("bad float");
        }
        if (k < plain.size() && (plain[k] == 'e' || plain[k] == 'E')) {
            ++k;
            if (k < plain.size() && (plain[k] == '+' || plain[k] == '-')) ++k;
            const std::size_t exp = k;
            while (k < plain.size() && std::isdigit(static_cast<unsigned char>(plain[k]))) ++k;
            if (k == exp) throw Error("bad float exponent");
        }
        if (k != plain.size()) throw Error("bad float");
        const double v = std::strtod(plain.c_str(), nullptr);
        return negative ? -v : v;
    }
};

}  // namespace

bool parse_toml(const std::string& text, json& out, std::string* error) {
    try {
        Parser parser(text);   // a byte-order mark is an error, as for tomllib.load (UTF-8, not UTF-8-SIG)
        out = parser.parse();
        return true;
    } catch (const std::exception& e) {
        if (error) *error = e.what();
        return false;
    }
}

}  // namespace t98
