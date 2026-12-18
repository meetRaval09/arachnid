#!/usr/bin/env python3
"""
ARACHNID - BRUTAL C++ / EMBEDDED TEST
=====================================
    python qa_cpp_brutal.py

A parcel depot written in C++17 (stock, orders, reports, worker threads, delivery vehicles, a label cache, raw buffers,
packing stations), one old C file (the drop folder and the label printer) and two Arduino sketches (a parking barrier on
an Uno, a rain gauge on an ESP32), with 47 memory, STL, thread and interrupt bugs hidden the way they hide in real code:
erase(it) followed by the loop's own ++it - in a for loop AND in a while loop, std::remove_if with no erase, a
`std::string&` to lines.front() kept while push_back grows the vector, an iterator taken before push_back and used
after, push_back into the vector a range-for walks over, erase from the map a structured-binding range-for walks over,
`i <= items_.size()`, codes.size() - 1 on an empty list, draft read after std::move(draft), van-> after
std::move(van), `(a + b).c_str()` and a string_view of a temporary, comparators with <= and >=, std::accumulate
of doubles from int 0, map[key] in a check, new[] freed with delete, malloc freed with delete[], a class that owns new
memory with no destructor, a base class with no virtual destructor deleted through Vehicle* (class in the header, the
delete in the .cpp), a std::thread never joined, a strdup on every loop turn, a pointer given new memory while it
still holds memory, an opendir and a socket never closed, a non-volatile ISR flag, Serial / delay() / String inside
interrupts, `int bootTime = millis()` on an Uno, `millis() > start + 5000`, multi-byte values torn by an interrupt,
waits with no time limit, a String built in loop() on a 2 KB board ... and its
CLEAN TWIN: the same program with every bug fixed plus correct code that LOOKS like the bugs (`it = c.erase(it)` in
for and while loops, the erase-remove idiom, an index loop that adds kit parts while it grows the vector, `i + 1 <
size()`, size() - 1 behind an empty() check, the reference taken AFTER the pushes, std::move then a reset, `<` and `>`
comparators, accumulate from 0.0 and of ints from 0, map.find() / count() before [], new[] / delete[], new / delete,
malloc / free, unique_ptr<char[]> members, a raw pointer member that owns nothing, a virtual destructor, a `final`
class, threads joined in a loop and in a destructor, strdup freed on every turn, free() before the second malloc,
delete[] before the second new[], opendir / closedir, a socket closed, a file descriptor returned to the caller,
std::remove("file") that deletes a file, IRAM_ATTR on an ESP32, `while (WiFi...)` with a delay ...).

The C++ twins compile with g++ -std=c++17 -Wall -Wextra; the clean twin also runs clean under AddressSanitizer and
LeakSanitizer (both checked here when g++ / gcc are installed).
Passes only if a full scan finds EVERY hidden bug on its exact line, and finds NOTHING AT ALL on the clean twin.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEDGER = HERE / "reports" / "ledger.jsonl"

SHOP = {
 "firmware/gate/gate.ino": "// Parking barrier: a sensor on pin 2 sees a car, the barrier opens for 5 seconds.\n#include <Arduino.h>\n\nconst int SENSOR_PIN = 2;\nconst int LED_PIN = 13;\n\nbool carWaiting = false;\nvolatile unsigned long carsCounted = 0;\nvolatile byte lastEdge = 0;\nvolatile int ticks = 0;\nunsigned long gateOpenedAt = 0;\n\nvoid logEvent(const char *what)\n{\n    Serial.print(\"event: \");\n    Serial.println(what);\n}\n\nvoid carArrived()\n{\n    carWaiting = true;\n    carsCounted++;\n    lastEdge = 1;\n    Serial.println(\"car!\");\n}\n\nISR(TIMER1_COMPA_vect)\n{\n    ticks++;\n    if (ticks % 1000 == 0)\n        logEvent(\"second\");\n    delay(1);\n}\n\nvoid setup()\n{\n    Serial.begin(9600);\n    pinMode(SENSOR_PIN, INPUT_PULLUP);\n    pinMode(LED_PIN, OUTPUT);\n    carsCounted = 0;\n    attachInterrupt(digitalPinToInterrupt(SENSOR_PIN), carArrived, FALLING);\n    int bootTime = millis();\n    Serial.println(bootTime);\n}\n\nvoid openGate()\n{\n    digitalWrite(LED_PIN, HIGH);\n    gateOpenedAt = millis();\n}\n\nvoid waitForCarToLeave()\n{\n    while (digitalRead(SENSOR_PIN) == LOW);\n}\n\nvoid loop()\n{\n    if (carWaiting) {\n        carWaiting = false;\n        openGate();\n        waitForCarToLeave();\n    }\n    if (millis() > gateOpenedAt + 5000) {\n        digitalWrite(LED_PIN, LOW);\n    }\n    if (carsCounted % 10 == 0 && lastEdge) {\n        Serial.println(\"ten more cars\");\n    }\n    if (ticks >= 100) {\n        Serial.println(\"timer running\");\n    }\n    String status = \"cars: \";\n    status += \"counted\";\n    Serial.println(status);\n}\n",
 "firmware/rain/rain.ino": "// Rain gauge on an ESP32: every tip of the bucket fires an interrupt on pin 27.\n#include <WiFi.h>\n\nconst int RAIN_PIN = 27;\nvolatile uint64_t rainTicks = 0;\nvolatile bool rainFlag = false;\nvolatile uint32_t secondsUp = 0;\nhw_timer_t *timer = NULL;\nunsigned long lastSend = 0;\n\nvoid IRAM_ATTR onRain()\n{\n    rainTicks++;\n    rainFlag = true;\n}\n\nvoid IRAM_ATTR onTimer()\n{\n    secondsUp++;\n    String msg = \"tick\";\n}\n\nvoid setup()\n{\n    Serial.begin(115200);\n    pinMode(RAIN_PIN, INPUT);\n    attachInterrupt(RAIN_PIN, onRain, RISING);\n    timer = timerBegin(0, 80, true);\n    timerAttachInterrupt(timer, &onTimer, true);\n    timerAlarmWrite(timer, 1000000, true);\n    timerAlarmEnable(timer);\n    while (WiFi.status() != WL_CONNECTED) {\n        delay(100);\n    }\n}\n\nvoid loop()\n{\n    while (!rainFlag);\n    rainFlag = false;\n    uint64_t total = rainTicks;\n    if (micros() >= lastSend + 1000000) {\n        lastSend = micros();\n        String line = String((unsigned long)total);\n        Serial.println(line);\n    }\n    Serial.println(secondsUp);\n}\n",
 "src/cache.hpp": "// A small cache of recent label images.\n#pragma once\n#include <cstring>\n#include <memory>\n\nclass LabelCache {\npublic:\n    explicit LabelCache(int slots) : slots_(slots), data_(new char[slots * 64]), last_(std::make_unique<char[]>(64))\n    {\n        std::memset(data_, 0, slots * 64);\n    }\n    LabelCache(const LabelCache&) = delete;\n    LabelCache& operator=(const LabelCache&) = delete;\n    char* slot(int i) { return data_ + (i % slots_) * 64; }\n    char* last() { return last_.get(); }\n\nprivate:\n    int slots_;\n    char* data_;\n    std::unique_ptr<char[]> last_;\n};\n\nclass Ticket {\npublic:\n    Ticket() : text_(nullptr) {}\n    void set(const char* t) { text_ = t; }\n    const char* text() const { return text_; }\n\nprivate:\n    const char* text_;\n};\n",
 "src/legacy_io.c": "/* Old C helpers: reading the drop folder and the label printer socket. */\n#include <dirent.h>\n#include <fcntl.h>\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <sys/socket.h>\n#include <unistd.h>\n\n/* How many files wait in the drop folder. */\nint count_drops(const char *path)\n{\n    DIR *dir = opendir(path);\n    struct dirent *e;\n    int n = 0;\n    if (dir == NULL)\n        return -1;\n    while ((e = readdir(dir)) != NULL) {\n        if (e->d_name[0] != '.')\n            n++;\n    }\n    return n;\n}\n\n/* The first line of every name, joined with commas. */\nchar *join_names(const char **names, int n)\n{\n    char *out = malloc(1);\n    char *line;\n    int i;\n    if (out == NULL)\n        return NULL;\n    out[0] = '\\0';\n    for (i = 0; i < n; i++) {\n        size_t len = strlen(out) + strlen(names[i]) + 2;\n        char *bigger = realloc(out, len);\n        if (bigger == NULL) {\n            free(out);\n            return NULL;\n        }\n        out = bigger;\n        line = strdup(names[i]);\n        if (line == NULL)\n            continue;\n        strcat(out, line);\n        strcat(out, \",\");\n    }\n    return out;\n}\n\n/* A fresh buffer for the next label; the old one is given back first. */\nchar *next_label(char *old, size_t size)\n{\n    char *buf = old;\n    free(buf);\n    buf = malloc(size);\n    if (buf != NULL)\n        memset(buf, 0, size);\n    return buf;\n}\n\n/* The label template: the shop's own one, or the default when it is too short to be real. */\nchar *load_template(const char *own, const char *fallback)\n{\n    char *t = strdup(own);\n    if (t == NULL)\n        return NULL;\n    if (strlen(t) < 3) {\n        t = strdup(fallback);\n    }\n    return t;\n}\n\n/* Opens the printer's port and hands it to the caller. */\nint printer_open(const char *dev)\n{\n    int fd = open(dev, O_WRONLY);\n    if (fd < 0)\n        return -1;\n    return fd;\n}\n\n/* Is the label printer's network port there at all? */\nint printer_alive(void)\n{\n    int s = socket(AF_INET, SOCK_STREAM, 0);\n    if (s < 0)\n        return 0;\n    return 1;\n}\n\n/* Reads up to `max` labels, each into its own buffer. */\nint read_labels(FILE *f, char **out, int max)\n{\n    int n = 0;\n    char *buf;\n    while (n < max) {\n        buf = malloc(128);\n        if (buf == NULL)\n            break;\n        if (fgets(buf, 128, f) == NULL) {\n            free(buf);\n            break;\n        }\n        out[n++] = buf;\n    }\n    return n;\n}\n",
 "src/main.cpp": "// Runs every part once so the program can be checked with AddressSanitizer.\n#include \"cache.hpp\"\n#include \"stock.hpp\"\n#include \"vehicles.hpp\"\n\n#include <cstdio>\n#include <cstdlib>\n#include <unistd.h>\n#include <map>\n#include <string>\n#include <vector>\n\nstruct Order {\n    std::string customer;\n    std::vector<std::string> codes;\n};\n\nstd::vector<std::string> pickingList(Stock& stock, const Order& order);\nstd::vector<std::string> mergeRuns(const std::vector<std::string>& codes);\nstd::vector<Order> forCustomer(std::vector<Order> all, const std::string& who);\nstd::string takeNote(std::string& draft);\nstd::map<std::string, int> tally(const std::vector<Order>& orders);\nint ordersOf(const std::map<std::string, int>& counts, const std::string& code);\nvoid printReport(const Stock& stock);\nstd::vector<double> topPrices(std::vector<double> prices, size_t n);\nstd::string footer(const std::vector<std::string>& lines);\nvoid expandKits(std::vector<std::string>& codes);\nvoid dropUnused(std::map<std::string, int>& counts);\nbool reorderNeeded(std::map<std::string, int>& counts, const std::string& code);\nint closeIdle(std::map<int, int>& idleMinutes, int limit);\nstd::string addShift(std::vector<std::string>& shift, const std::vector<class Station>& stations);\nchar* badgeText(char* old, const std::string& who);\nvoid raiseWaiting(std::map<std::string, int>& waiting, const std::vector<std::string>& names);\nint clearExport(const char* path);\nstd::vector<std::string> handOver(std::vector<std::string>& queue);\nint printBatch(int count);\nint printOne(int id);\nint checksum(const char* data, int n);\nint widest(int n);\nextern \"C\" {\nint count_drops(const char* path);\nchar* join_names(const char** names, int n);\nchar* next_label(char* old, size_t size);\nint printer_alive(void);\nchar* load_template(const char* own, const char* fallback);\nint printer_open(const char* dev);\nint read_labels(FILE* f, char** out, int max);\n}\n\nint main()\n{\n    Stock stock;\n    stock.add(Item{\"A1\", \"tape\", 3, 1.5});\n    stock.add(Item{\"B2\", \"box\", 0, 0.75});\n    stock.add(Item{\"C3\", \"label\", 9, 0.1});\n    stock.restock({\"A1\", \"D4\"}, 2);\n    stock.dropEmpty();\n    stock.dropCode(\"C3\");\n    Order order{\"ann\", {\"A1\", \"D4\", \"Z9\"}};\n    auto list = pickingList(stock, order);\n    auto runs = mergeRuns({\"A1\", \"A1\", \"D4\"});\n    auto empty = mergeRuns({});\n    std::vector<Order> all{order, Order{\"bob\", {\"A1\"}}};\n    auto mine = forCustomer(all, \"ann\");\n    std::string draft = \"fragile\";\n    std::string note = takeNote(draft);\n    auto counts = tally(all);\n    std::vector<std::string> kit{\"KIT-A1\", \"B2\"};\n    expandKits(kit);\n    counts[\"unused\"] = 0;\n    dropUnused(counts);\n    bool again = reorderNeeded(counts, \"A1\");\n    char* tpl = load_template(\"ab\", \"default\");\n    std::printf(\"%zu %zu %d %s\\n\", kit.size(), counts.size(), again ? 1 : 0, tpl);\n    std::free(tpl);\n    std::map<int, int> idle{{1, 5}, {2, 50}, {3, 70}};\n    int closedNow = closeIdle(idle, 30);\n    std::vector<std::string> shift{\"early\"};\n    char* badge = badgeText(nullptr, \"ann\");\n    badge = badgeText(badge, \"bob\");\n    std::map<std::string, int> waiting{{\"desk\", 1}};\n    raiseWaiting(waiting, {\"desk\", \"dock\"});\n    std::vector<std::string> queue{\"p1\", \"p2\"};\n    auto nextShift = handOver(queue);\n    std::printf(\"%d %s %d %zu %zu %d\\n\", closedNow, badge, waiting[\"desk\"], nextShift.size(), queue.size(), clearExport(\"/tmp/no-such-export\"));\n    delete[] badge;\n    (void)shift;\n    int port = printer_open(\"/dev/null\");\n    if (port >= 0) {\n        close(port);\n    }\n    char* labelsRead[4] = {nullptr, nullptr, nullptr, nullptr};\n    FILE* src = std::fopen(\"/etc/hostname\", \"r\");\n    int got = src ? read_labels(src, labelsRead, 4) : 0;\n    if (src) {\n        std::fclose(src);\n    }\n    for (int i = 0; i < got; ++i) {\n        std::free(labelsRead[i]);\n    }\n    printReport(stock);\n    auto top = topPrices({1.0, 3.0, 3.0, 2.0}, 2);\n    std::string f1 = footer(list);\n    std::string f2 = footer({});\n    int labels = printBatch(3) + printOne(7);\n    LabelCache cache(4);\n    std::snprintf(cache.slot(5), 64, \"%s\", \"slot\");\n    Ticket ticket;\n    ticket.set(\"T-1\");\n    const char* names[] = {\"one\", \"two\"};\n    char* joined = join_names(names, 2);\n    char* label = next_label(nullptr, 32);\n    label = next_label(label, 64);\n    std::free(label);\n    std::printf(\"%zu %zu %zu %zu %s %d %d %.1f %s %s %d %d %d %s %s %d %d %s\\n\", list.size(), runs.size(), empty.size(), mine.size(),\n                note.c_str(), ordersOf(counts, \"A1\"), stock.countOf(\"A1\"), stock.value(), f1.c_str(), f2.c_str(), labels,\n                checksum(\"abc\", 3), widest(4), cache.slot(1), ticket.text(), fleetCapacity(), count_drops(\".\"), joined ? joined : \"\");\n    std::free(joined);\n    std::printf(\"%d %zu\\n\", printer_alive(), top.size());\n    return 0;\n}\n",
 "src/orders.cpp": "// Turning orders into picking lists.\n#include \"stock.hpp\"\n\n#include <map>\n#include <string>\n#include <utility>\n#include <vector>\n\nstruct Order {\n    std::string customer;\n    std::vector<std::string> codes;\n};\n\n// Each order's first line is printed on the label; the rest go on the slip.\nstd::vector<std::string> pickingList(Stock& stock, const Order& order)\n{\n    std::vector<std::string> lines;\n    lines.push_back(\"customer: \" + order.customer);\n    std::string& header = lines.front();\n    for (const auto& code : order.codes) {\n        if (stock.known(code)) {\n            lines.push_back(code);\n        }\n    }\n    header += \" (\" + std::to_string(lines.size() - 1) + \" items)\";\n    return lines;\n}\n\n// Neighbouring codes that are the same are merged into one line with a count.\nstd::vector<std::string> mergeRuns(const std::vector<std::string>& codes)\n{\n    std::vector<std::string> out;\n    int run = 1;\n    for (size_t i = 0; i < codes.size() - 1; ++i) {\n        if (codes[i] == codes[i + 1]) {\n            ++run;\n        } else {\n            out.push_back(codes[i] + \" x\" + std::to_string(run));\n            run = 1;\n        }\n    }\n    out.push_back(codes.back() + \" x\" + std::to_string(run));\n    return out;\n}\n\n// The orders of one customer, oldest first.\nstd::vector<Order> forCustomer(std::vector<Order> all, const std::string& who)\n{\n    std::vector<Order> mine;\n    for (auto& order : all) {\n        if (order.customer == who) {\n            mine.push_back(std::move(order));\n        }\n    }\n    return mine;\n}\n\nstd::string takeNote(std::string& draft)\n{\n    std::string note = std::move(draft);\n    note += \" (\" + draft + \")\";\n    draft = \"(empty)\";\n    return note;\n}\n\n// How often each code was ordered.\nstd::map<std::string, int> tally(const std::vector<Order>& orders)\n{\n    std::map<std::string, int> counts;\n    for (const auto& order : orders) {\n        for (const auto& code : order.codes) {\n            counts[code] += 1;\n        }\n    }\n    return counts;\n}\n\nint ordersOf(const std::map<std::string, int>& counts, const std::string& code)\n{\n    auto it = counts.find(code);\n    if (it != counts.end()) {\n        return it->second;\n    }\n    return 0;\n}\n\n// A kit code \"KIT-x\" also needs its part \"x\" picked. New parts are added at the end.\nvoid expandKits(std::vector<std::string>& codes)\n{\n    for (const auto& code : codes) {\n        if (code.rfind(\"KIT-\", 0) == 0) {\n            codes.push_back(code.substr(4));\n        }\n    }\n}\n\n// Codes nobody ordered are dropped from the tally.\nvoid dropUnused(std::map<std::string, int>& counts)\n{\n    for (auto& [code, n] : counts) {\n        if (n == 0) {\n            counts.erase(code);\n        }\n    }\n}\n\nbool reorderNeeded(std::map<std::string, int>& counts, const std::string& code)\n{\n    if (counts[code] > 10) {\n        return true;\n    }\n    return false;\n}\n",
 "src/raw.cpp": "// Old code that still handles raw buffers.\n#include <cstdlib>\n#include <cstring>\n\nint checksum(const char* data, int n)\n{\n    unsigned char* copy = new unsigned char[n];\n    std::memcpy(copy, data, n);\n    int sum = 0;\n    for (int i = 0; i < n; ++i) {\n        sum += copy[i];\n    }\n    delete copy;\n    return sum;\n}\n\nint widest(int n)\n{\n    int* widths = static_cast<int*>(std::malloc(n * sizeof(int)));\n    int best = 0;\n    for (int i = 0; i < n; ++i) {\n        widths[i] = i * 3;\n        best = widths[i] > best ? widths[i] : best;\n    }\n    delete[] widths;\n    double* one = new double(2.5);\n    best += static_cast<int>(*one);\n    delete one;\n    return best;\n}\n",
 "src/report.cpp": "// The end-of-day report.\n#include \"stock.hpp\"\n\n#include <algorithm>\n#include <cstdio>\n#include <numeric>\n#include <string>\n#include <string_view>\n#include <vector>\n\nstatic std::string money(double v)\n{\n    char buf[32];\n    std::snprintf(buf, sizeof buf, \"%.2f\", v);\n    return buf;\n}\n\nvoid printReport(const Stock& stock)\n{\n    std::vector<Item> sorted = stock.items();\n    std::sort(sorted.begin(), sorted.end(), [](const Item& a, const Item& b) { return a.count <= b.count; });\n    for (const auto& item : sorted) {\n        const char* text = (item.code + \"  \" + std::to_string(item.count) + \"  \" + money(item.price)).c_str();\n        std::printf(\"%s\\n\", text);\n    }\n    std::vector<double> prices;\n    for (const auto& item : sorted) {\n        prices.push_back(item.price);\n    }\n    double total = std::accumulate(prices.begin(), prices.end(), 0);\n    std::printf(\"price total %s\\n\", money(total).c_str());\n    std::vector<int> counts;\n    for (const auto& item : sorted) {\n        counts.push_back(item.count);\n    }\n    int pieces = std::accumulate(counts.begin(), counts.end(), 0);\n    std::string_view shown = std::to_string(pieces) + \" pieces\";\n    std::printf(\"%.*s\\n\", static_cast<int>(shown.size()), shown.data());\n}\n\n// Biggest prices first; equal prices keep their order.\nstd::vector<double> topPrices(std::vector<double> prices, size_t n)\n{\n    std::stable_sort(prices.begin(), prices.end(), [](double a, double b) { return a >= b; });\n    if (prices.size() > n) {\n        prices.resize(n);\n    }\n    return prices;\n}\n\n// The last few lines of the report, for the screen at the door.\nstd::string footer(const std::vector<std::string>& lines)\n{\n    std::string out;\n    for (size_t i = 0; i < lines.size() - 1; ++i) {\n        out += lines[i] + \" | \";\n    }\n    out += lines.back();\n    return out;\n}\n",
 "src/sessions.cpp": "// Logged-in packing stations and their open sessions.\n#include <cstdio>\n#include <map>\n#include <string>\n#include <thread>\n#include <utility>\n#include <vector>\n\nclass Station {\npublic:\n    explicit Station(std::string name) : name_(std::move(name)), printer_([] {}) {}\n    ~Station()\n    {\n        if (printer_.joinable()) {\n            printer_.join();\n        }\n    }\n    const std::string& name() const { return name_; }\n\nprivate:\n    std::string name_;\n    std::thread printer_;\n};\n\n// Sessions idle for too long are closed.\nint closeIdle(std::map<int, int>& idleMinutes, int limit)\n{\n    int closed = 0;\n    auto it = idleMinutes.begin();\n    while (it != idleMinutes.end()) {\n        if (it->second > limit) {\n            idleMinutes.erase(it);\n            ++closed;\n        }\n        ++it;\n    }\n    return closed;\n}\n\n// Adds the stations' names to the shift list and returns the first new one.\nstd::string addShift(std::vector<std::string>& shift, const std::vector<Station>& stations)\n{\n    size_t first = shift.size();\n    auto it = shift.begin();\n    for (const auto& st : stations) {\n        shift.push_back(st.name());\n    }\n    it += static_cast<long>(first);\n    return it == shift.end() ? std::string() : *it;\n}\n\n// The badge text is rebuilt for every scan; the old text is handed back first.\nchar* badgeText(char* old, const std::string& who)\n{\n    delete[] old;\n    char* text = new char[who.size() + 1];\n    std::snprintf(text, who.size() + 1, \"%s\", who.c_str());\n    if (who.size() < 2) {\n        text = new char[8];\n        std::snprintf(text, 8, \"%s\", \"guest\");\n    }\n    return text;\n}\n\n// Waiting counts per station: only stations that already have a count are raised.\nvoid raiseWaiting(std::map<std::string, int>& waiting, const std::vector<std::string>& names)\n{\n    for (const auto& n : names) {\n        if (waiting[n] < 99) {\n            waiting[n] += 1;\n        }\n    }\n}\n\n// Old exports are deleted from disk when a shift ends.\nint clearExport(const char* path)\n{\n    return std::remove(path);\n}\n\n// The queue is handed to the next shift; this station starts a new one.\nstd::vector<std::string> handOver(std::vector<std::string>& queue)\n{\n    std::vector<std::string> next = std::move(queue);\n    queue.push_back(\"start\");\n    return next;\n}\n",
 "src/stock.cpp": "#include \"stock.hpp\"\n\n#include <algorithm>\n#include <numeric>\n\nvoid Stock::add(const Item& item)\n{\n    items_.push_back(item);\n    seen_[item.code] += 1;\n}\n\n// Items that ran out are taken off the list.\nvoid Stock::dropEmpty()\n{\n    for (auto it = items_.begin(); it != items_.end(); ++it) {\n        if (it->count == 0) {\n            items_.erase(it);\n        }\n    }\n}\n\nvoid Stock::dropCode(const std::string& code)\n{\n    std::remove_if(items_.begin(), items_.end(), [&](const Item& i) { return i.code == code; });\n}\n\n// A delivery brings `amount` more of each listed code; unknown codes become new items.\nvoid Stock::restock(const std::vector<std::string>& codes, int amount)\n{\n    std::vector<Item> fresh;\n    for (const auto& code : codes) {\n        bool found = false;\n        for (auto& item : items_) {\n            if (item.code == code) {\n                item.count += amount;\n                found = true;\n            }\n        }\n        if (!found) {\n            fresh.push_back(Item{code, code, amount, 0.0});\n        }\n    }\n    for (const auto& item : fresh) {\n        items_.push_back(item);\n    }\n}\n\nint Stock::countOf(const std::string& code) const\n{\n    for (size_t i = 0; i <= items_.size(); ++i) {\n        if (items_[i].code == code) {\n            return items_[i].count;\n        }\n    }\n    return 0;\n}\n\nbool Stock::known(const std::string& code) const\n{\n    return seen_.count(code) > 0;\n}\n\ndouble Stock::value() const\n{\n    std::vector<double> parts;\n    for (const auto& item : items_) {\n        parts.push_back(item.count * item.price);\n    }\n    return std::accumulate(parts.begin(), parts.end(), 0);\n}\n",
 "src/stock.hpp": "// Stock kept by the depot: every item has a code, a name, a count and a price.\n#pragma once\n#include <map>\n#include <string>\n#include <vector>\n\nstruct Item {\n    std::string code;\n    std::string name;\n    int count = 0;\n    double price = 0.0;\n};\n\nclass Stock {\npublic:\n    void add(const Item& item);\n    void dropEmpty();\n    void dropCode(const std::string& code);\n    void restock(const std::vector<std::string>& codes, int amount);\n    int countOf(const std::string& code) const;\n    bool known(const std::string& code) const;\n    double value() const;\n    const std::vector<Item>& items() const { return items_; }\n    std::vector<Item>& items() { return items_; }\n\nprivate:\n    std::vector<Item> items_;\n    std::map<std::string, int> seen_;\n};\n",
 "src/vehicles.cpp": "#include \"vehicles.hpp\"\n\nint fleetCapacity()\n{\n    std::vector<std::unique_ptr<Vehicle>> fleet;\n    auto van = std::make_unique<Van>();\n    van->addStop(\"depot\");\n    fleet.push_back(std::move(van));\n    fleet.push_back(std::make_unique<Bike>());\n    int total = van->capacity();\n    for (size_t i = 1; i < fleet.size(); ++i) {\n        total += fleet[i]->capacity();\n    }\n    Vehicle* spare = new Van();\n    total += spare->capacity();\n    delete spare;\n    return total;\n}\n",
 "src/vehicles.hpp": "// Delivery vehicles. A van and a bike share one interface.\n#pragma once\n#include <memory>\n#include <string>\n#include <vector>\n\nclass Vehicle {\npublic:\n    virtual int capacity() const = 0;\n    virtual std::string name() const = 0;\n};\n\nclass Van : public Vehicle {\npublic:\n    Van() : stops_(new std::vector<std::string>()) {}\n    int capacity() const override { return 40; }\n    std::string name() const override { return \"van\"; }\n    void addStop(const std::string& s) { stops_->push_back(s); }\n\nprivate:\n    std::vector<std::string>* stops_;\n};\n\nclass Bike final : public Vehicle {\npublic:\n    int capacity() const override { return 4; }\n    std::string name() const override { return \"bike\"; }\n};\n\nint fleetCapacity();\n",
 "src/workers.cpp": "// Background work: labels are printed while the next order is picked.\n#include <atomic>\n#include <thread>\n#include <vector>\n\nstatic std::atomic<int> printed{0};\n\nstatic void printLabel(int id)\n{\n    printed += id > 0 ? 1 : 0;\n}\n\nint printBatch(int count)\n{\n    std::vector<std::thread> crew;\n    for (int i = 0; i < count; ++i) {\n        crew.emplace_back(printLabel, i + 1);\n    }\n    for (auto& t : crew) {\n        t.join();\n    }\n    return printed.load();\n}\n\nint printOne(int id)\n{\n    std::thread worker(printLabel, id);\n    return printed.load();\n}\n"
}

CLEAN = {
 "firmware/gate/gate.ino": "// Parking barrier: a sensor on pin 2 sees a car, the barrier opens for 5 seconds.\n#include <Arduino.h>\n#include <util/atomic.h>\n\nconst int SENSOR_PIN = 2;\nconst int LED_PIN = 13;\nconst unsigned long OPEN_MS = 5000;\n\nvolatile bool carWaiting = false;\nvolatile unsigned long carsCounted = 0;\nvolatile byte lastEdge = 0;\nvolatile int ticks = 0;\nvolatile bool secondPassed = false;\nunsigned long gateOpenedAt = 0;\nchar statusLine[32];\nString banner;\n\nvoid logEvent(const char *what)\n{\n    Serial.print(\"event: \");\n    Serial.println(what);\n}\n\nvoid carArrived()\n{\n    carWaiting = true;\n    carsCounted++;\n    lastEdge = 1;\n    delayMicroseconds(5);\n}\n\nISR(TIMER1_COMPA_vect)\n{\n    ticks++;\n    if (ticks % 1000 == 0)\n        secondPassed = true;\n}\n\nvoid setup()\n{\n    Serial.begin(9600);\n    pinMode(SENSOR_PIN, INPUT_PULLUP);\n    pinMode(LED_PIN, OUTPUT);\n    carsCounted = 0;\n    ticks = 0;\n    banner.reserve(32);\n    attachInterrupt(digitalPinToInterrupt(SENSOR_PIN), carArrived, FALLING);\n    unsigned long bootTime = millis();\n    Serial.println(bootTime);\n    while (!(UCSR0A & (1 << UDRE0)));\n}\n\nvoid openGate()\n{\n    digitalWrite(LED_PIN, HIGH);\n    gateOpenedAt = millis();\n}\n\nbool waitForCarToLeave()\n{\n    unsigned long started = millis();\n    while (digitalRead(SENSOR_PIN) == LOW && millis() - started < 10000) {\n    }\n    return digitalRead(SENSOR_PIN) == HIGH;\n}\n\nvoid loop()\n{\n    unsigned long cars;\n    int t;\n    if (carWaiting) {\n        carWaiting = false;\n        openGate();\n        if (!waitForCarToLeave())\n            logEvent(\"car still there\");\n    }\n    if (millis() - gateOpenedAt >= OPEN_MS) {\n        digitalWrite(LED_PIN, LOW);\n    }\n    noInterrupts();\n    cars = carsCounted;\n    interrupts();\n    if (cars % 10 == 0 && lastEdge) {\n        Serial.println(\"ten more cars\");\n    }\n    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {\n        t = ticks;\n    }\n    if (t >= 100 || secondPassed) {\n        secondPassed = false;\n        logEvent(\"timer running\");\n    }\n    snprintf(statusLine, sizeof(statusLine), \"cars: %lu\", cars);\n    Serial.println(statusLine);\n    banner = \"cars\";\n    banner += \" counted\";\n    do {\n        t--;\n    } while (t > 0);\n}\n",
 "firmware/rain/rain.ino": "// Rain gauge on an ESP32: every tip of the bucket fires an interrupt on pin 27.\n#include <WiFi.h>\n\nconst int RAIN_PIN = 27;\nvolatile uint64_t rainTicks = 0;\nvolatile bool rainFlag = false;\nvolatile uint32_t secondsUp = 0;\nhw_timer_t *timer = NULL;\nportMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;\nunsigned long lastSend = 0;\nchar line[24];\n\nvoid IRAM_ATTR onRain()\n{\n    portENTER_CRITICAL_ISR(&mux);\n    rainTicks++;\n    portEXIT_CRITICAL_ISR(&mux);\n    rainFlag = true;\n}\n\nvoid IRAM_ATTR onTimer()\n{\n    secondsUp++;\n}\n\nbool connectWifi(unsigned long limitMs)\n{\n    unsigned long started = millis();\n    while (WiFi.status() != WL_CONNECTED) {\n        if (millis() - started > limitMs)\n            return false;\n        delay(100);\n    }\n    return true;\n}\n\nvoid setup()\n{\n    Serial.begin(115200);\n    pinMode(RAIN_PIN, INPUT);\n    attachInterrupt(RAIN_PIN, onRain, RISING);\n    timer = timerBegin(0, 80, true);\n    timerAttachInterrupt(timer, &onTimer, true);\n    timerAlarmWrite(timer, 1000000, true);\n    timerAlarmEnable(timer);\n    if (!connectWifi(15000))\n        Serial.println(\"no wifi, logging offline\");\n}\n\nvoid loop()\n{\n    if (!rainFlag)\n        return;\n    rainFlag = false;\n    portENTER_CRITICAL(&mux);\n    uint64_t total = rainTicks;\n    portEXIT_CRITICAL(&mux);\n    if (micros() - lastSend >= 1000000UL) {\n        lastSend = micros();\n        snprintf(line, sizeof(line), \"%lu\", (unsigned long)total);\n        Serial.println(line);\n    }\n    Serial.println(secondsUp);\n}\n",
 "src/cache.hpp": "// A small cache of recent label images.\n#pragma once\n#include <cstring>\n#include <memory>\n\nclass LabelCache {\npublic:\n    explicit LabelCache(int slots) : slots_(slots), data_(new char[slots * 64]), last_(std::make_unique<char[]>(64))\n    {\n        std::memset(data_, 0, slots * 64);\n    }\n    ~LabelCache() { delete[] data_; }\n    LabelCache(const LabelCache&) = delete;\n    LabelCache& operator=(const LabelCache&) = delete;\n    char* slot(int i) { return data_ + (i % slots_) * 64; }\n    char* last() { return last_.get(); }\n\nprivate:\n    int slots_;\n    char* data_;\n    std::unique_ptr<char[]> last_;\n};\n\nclass Ticket {\npublic:\n    Ticket() : text_(nullptr) {}\n    void set(const char* t) { text_ = t; }\n    const char* text() const { return text_; }\n\nprivate:\n    const char* text_;\n};\n",
 "src/legacy_io.c": "/* Old C helpers: reading the drop folder and the label printer socket. */\n#include <dirent.h>\n#include <fcntl.h>\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <sys/socket.h>\n#include <unistd.h>\n\n/* How many files wait in the drop folder. */\nint count_drops(const char *path)\n{\n    DIR *dir = opendir(path);\n    struct dirent *e;\n    int n = 0;\n    if (dir == NULL)\n        return -1;\n    while ((e = readdir(dir)) != NULL) {\n        if (e->d_name[0] != '.')\n            n++;\n    }\n    closedir(dir);\n    return n;\n}\n\n/* The first line of every name, joined with commas. */\nchar *join_names(const char **names, int n)\n{\n    char *out = malloc(1);\n    char *line;\n    int i;\n    if (out == NULL)\n        return NULL;\n    out[0] = '\\0';\n    for (i = 0; i < n; i++) {\n        size_t len = strlen(out) + strlen(names[i]) + 2;\n        char *bigger = realloc(out, len);\n        if (bigger == NULL) {\n            free(out);\n            return NULL;\n        }\n        out = bigger;\n        line = strdup(names[i]);\n        if (line == NULL)\n            continue;\n        strcat(out, line);\n        strcat(out, \",\");\n        free(line);\n    }\n    return out;\n}\n\n/* A fresh buffer for the next label; the old one is given back first. */\nchar *next_label(char *old, size_t size)\n{\n    char *buf = old;\n    free(buf);\n    buf = malloc(size);\n    if (buf != NULL)\n        memset(buf, 0, size);\n    return buf;\n}\n\n/* The label template: the shop's own one, or the default when it is too short to be real. */\nchar *load_template(const char *own, const char *fallback)\n{\n    char *t = strdup(own);\n    if (t == NULL)\n        return NULL;\n    if (strlen(t) < 3) {\n        free(t);\n        t = strdup(fallback);\n    }\n    return t;\n}\n\n/* Opens the printer's port and hands it to the caller. */\nint printer_open(const char *dev)\n{\n    int fd = open(dev, O_WRONLY);\n    if (fd < 0)\n        return -1;\n    return fd;\n}\n\n/* Is the label printer's network port there at all? */\nint printer_alive(void)\n{\n    int s = socket(AF_INET, SOCK_STREAM, 0);\n    if (s < 0)\n        return 0;\n    close(s);\n    return 1;\n}\n\n/* Reads up to `max` labels, each into its own buffer. */\nint read_labels(FILE *f, char **out, int max)\n{\n    int n = 0;\n    char *buf;\n    while (n < max) {\n        buf = malloc(128);\n        if (buf == NULL)\n            break;\n        if (fgets(buf, 128, f) == NULL) {\n            free(buf);\n            break;\n        }\n        out[n++] = buf;\n    }\n    return n;\n}\n",
 "src/main.cpp": "// Runs every part once so the program can be checked with AddressSanitizer.\n#include \"cache.hpp\"\n#include \"stock.hpp\"\n#include \"vehicles.hpp\"\n\n#include <cstdio>\n#include <cstdlib>\n#include <unistd.h>\n#include <map>\n#include <string>\n#include <vector>\n\nstruct Order {\n    std::string customer;\n    std::vector<std::string> codes;\n};\n\nstd::vector<std::string> pickingList(Stock& stock, const Order& order);\nstd::vector<std::string> mergeRuns(const std::vector<std::string>& codes);\nstd::vector<Order> forCustomer(std::vector<Order> all, const std::string& who);\nstd::string takeNote(std::string& draft);\nstd::map<std::string, int> tally(const std::vector<Order>& orders);\nint ordersOf(const std::map<std::string, int>& counts, const std::string& code);\nvoid printReport(const Stock& stock);\nstd::vector<double> topPrices(std::vector<double> prices, size_t n);\nstd::string footer(const std::vector<std::string>& lines);\nvoid expandKits(std::vector<std::string>& codes);\nvoid dropUnused(std::map<std::string, int>& counts);\nbool reorderNeeded(std::map<std::string, int>& counts, const std::string& code);\nint closeIdle(std::map<int, int>& idleMinutes, int limit);\nstd::string addShift(std::vector<std::string>& shift, const std::vector<class Station>& stations);\nchar* badgeText(char* old, const std::string& who);\nvoid raiseWaiting(std::map<std::string, int>& waiting, const std::vector<std::string>& names);\nint clearExport(const char* path);\nstd::vector<std::string> handOver(std::vector<std::string>& queue);\nint printBatch(int count);\nint printOne(int id);\nint checksum(const char* data, int n);\nint widest(int n);\nextern \"C\" {\nint count_drops(const char* path);\nchar* join_names(const char** names, int n);\nchar* next_label(char* old, size_t size);\nint printer_alive(void);\nchar* load_template(const char* own, const char* fallback);\nint printer_open(const char* dev);\nint read_labels(FILE* f, char** out, int max);\n}\n\nint main()\n{\n    Stock stock;\n    stock.add(Item{\"A1\", \"tape\", 3, 1.5});\n    stock.add(Item{\"B2\", \"box\", 0, 0.75});\n    stock.add(Item{\"C3\", \"label\", 9, 0.1});\n    stock.restock({\"A1\", \"D4\"}, 2);\n    stock.dropEmpty();\n    stock.dropCode(\"C3\");\n    Order order{\"ann\", {\"A1\", \"D4\", \"Z9\"}};\n    auto list = pickingList(stock, order);\n    auto runs = mergeRuns({\"A1\", \"A1\", \"D4\"});\n    auto empty = mergeRuns({});\n    std::vector<Order> all{order, Order{\"bob\", {\"A1\"}}};\n    auto mine = forCustomer(all, \"ann\");\n    std::string draft = \"fragile\";\n    std::string note = takeNote(draft);\n    auto counts = tally(all);\n    std::vector<std::string> kit{\"KIT-A1\", \"B2\"};\n    expandKits(kit);\n    counts[\"unused\"] = 0;\n    dropUnused(counts);\n    bool again = reorderNeeded(counts, \"A1\");\n    char* tpl = load_template(\"ab\", \"default\");\n    std::printf(\"%zu %zu %d %s\\n\", kit.size(), counts.size(), again ? 1 : 0, tpl);\n    std::free(tpl);\n    std::map<int, int> idle{{1, 5}, {2, 50}, {3, 70}};\n    int closedNow = closeIdle(idle, 30);\n    std::vector<std::string> shift{\"early\"};\n    char* badge = badgeText(nullptr, \"ann\");\n    badge = badgeText(badge, \"bob\");\n    std::map<std::string, int> waiting{{\"desk\", 1}};\n    raiseWaiting(waiting, {\"desk\", \"dock\"});\n    std::vector<std::string> queue{\"p1\", \"p2\"};\n    auto nextShift = handOver(queue);\n    std::printf(\"%d %s %d %zu %zu %d\\n\", closedNow, badge, waiting[\"desk\"], nextShift.size(), queue.size(), clearExport(\"/tmp/no-such-export\"));\n    delete[] badge;\n    (void)shift;\n    int port = printer_open(\"/dev/null\");\n    if (port >= 0) {\n        close(port);\n    }\n    char* labelsRead[4] = {nullptr, nullptr, nullptr, nullptr};\n    FILE* src = std::fopen(\"/etc/hostname\", \"r\");\n    int got = src ? read_labels(src, labelsRead, 4) : 0;\n    if (src) {\n        std::fclose(src);\n    }\n    for (int i = 0; i < got; ++i) {\n        std::free(labelsRead[i]);\n    }\n    printReport(stock);\n    auto top = topPrices({1.0, 3.0, 3.0, 2.0}, 2);\n    std::string f1 = footer(list);\n    std::string f2 = footer({});\n    int labels = printBatch(3) + printOne(7);\n    LabelCache cache(4);\n    std::snprintf(cache.slot(5), 64, \"%s\", \"slot\");\n    Ticket ticket;\n    ticket.set(\"T-1\");\n    const char* names[] = {\"one\", \"two\"};\n    char* joined = join_names(names, 2);\n    char* label = next_label(nullptr, 32);\n    label = next_label(label, 64);\n    std::free(label);\n    std::printf(\"%zu %zu %zu %zu %s %d %d %.1f %s %s %d %d %d %s %s %d %d %s\\n\", list.size(), runs.size(), empty.size(), mine.size(),\n                note.c_str(), ordersOf(counts, \"A1\"), stock.countOf(\"A1\"), stock.value(), f1.c_str(), f2.c_str(), labels,\n                checksum(\"abc\", 3), widest(4), cache.slot(1), ticket.text(), fleetCapacity(), count_drops(\".\"), joined ? joined : \"\");\n    std::free(joined);\n    std::printf(\"%d %zu\\n\", printer_alive(), top.size());\n    return 0;\n}\n",
 "src/orders.cpp": "// Turning orders into picking lists.\n#include \"stock.hpp\"\n\n#include <map>\n#include <string>\n#include <utility>\n#include <vector>\n\nstruct Order {\n    std::string customer;\n    std::vector<std::string> codes;\n};\n\n// Each order's first line is printed on the label; the rest go on the slip.\nstd::vector<std::string> pickingList(Stock& stock, const Order& order)\n{\n    std::vector<std::string> lines;\n    lines.reserve(order.codes.size() + 1);\n    lines.push_back(\"customer: \" + order.customer);\n    for (const auto& code : order.codes) {\n        if (stock.known(code)) {\n            lines.push_back(code);\n        }\n    }\n    std::string& header = lines.front();\n    header += \" (\" + std::to_string(lines.size() - 1) + \" items)\";\n    return lines;\n}\n\n// Neighbouring codes that are the same are merged into one line with a count.\nstd::vector<std::string> mergeRuns(const std::vector<std::string>& codes)\n{\n    std::vector<std::string> out;\n    if (codes.empty()) {\n        return out;\n    }\n    int run = 1;\n    for (size_t i = 0; i + 1 < codes.size(); ++i) {\n        if (codes[i] == codes[i + 1]) {\n            ++run;\n        } else {\n            out.push_back(codes[i] + \" x\" + std::to_string(run));\n            run = 1;\n        }\n    }\n    out.push_back(codes.back() + \" x\" + std::to_string(run));\n    return out;\n}\n\n// The orders of one customer, oldest first.\nstd::vector<Order> forCustomer(std::vector<Order> all, const std::string& who)\n{\n    std::vector<Order> mine;\n    for (auto& order : all) {\n        if (order.customer == who) {\n            mine.push_back(std::move(order));\n        }\n    }\n    return mine;\n}\n\nstd::string takeNote(std::string& draft)\n{\n    std::string note = std::move(draft);\n    draft = \"(empty)\";\n    if (draft.empty()) {\n        return note;\n    }\n    return note + \" / \" + draft;\n}\n\n// How often each code was ordered.\nstd::map<std::string, int> tally(const std::vector<Order>& orders)\n{\n    std::map<std::string, int> counts;\n    for (const auto& order : orders) {\n        for (const auto& code : order.codes) {\n            counts[code] += 1;\n        }\n    }\n    return counts;\n}\n\nint ordersOf(const std::map<std::string, int>& counts, const std::string& code)\n{\n    auto it = counts.find(code);\n    if (it != counts.end()) {\n        return it->second;\n    }\n    return 0;\n}\n\n// A kit code \"KIT-x\" also needs its part \"x\" picked. New parts are added at the end.\nvoid expandKits(std::vector<std::string>& codes)\n{\n    for (size_t i = 0, n = codes.size(); i < n; ++i) {\n        if (codes[i].rfind(\"KIT-\", 0) == 0) {\n            codes.push_back(codes[i].substr(4));\n        }\n    }\n}\n\n// Codes nobody ordered are dropped from the tally.\nvoid dropUnused(std::map<std::string, int>& counts)\n{\n    for (auto it = counts.begin(); it != counts.end();) {\n        if (it->second == 0) {\n            it = counts.erase(it);\n        } else {\n            ++it;\n        }\n    }\n}\n\nbool reorderNeeded(std::map<std::string, int>& counts, const std::string& code)\n{\n    auto it = counts.find(code);\n    if (it != counts.end() && it->second > 10) {\n        return true;\n    }\n    return false;\n}\n",
 "src/raw.cpp": "// Old code that still handles raw buffers.\n#include <cstdlib>\n#include <cstring>\n\nint checksum(const char* data, int n)\n{\n    unsigned char* copy = new unsigned char[n];\n    std::memcpy(copy, data, n);\n    int sum = 0;\n    for (int i = 0; i < n; ++i) {\n        sum += copy[i];\n    }\n    delete[] copy;\n    return sum;\n}\n\nint widest(int n)\n{\n    int* widths = static_cast<int*>(std::malloc(n * sizeof(int)));\n    int best = 0;\n    for (int i = 0; i < n; ++i) {\n        widths[i] = i * 3;\n        best = widths[i] > best ? widths[i] : best;\n    }\n    std::free(widths);\n    double* one = new double(2.5);\n    best += static_cast<int>(*one);\n    delete one;\n    return best;\n}\n",
 "src/report.cpp": "// The end-of-day report.\n#include \"stock.hpp\"\n\n#include <algorithm>\n#include <cstdio>\n#include <numeric>\n#include <string>\n#include <string_view>\n#include <vector>\n\nstatic std::string money(double v)\n{\n    char buf[32];\n    std::snprintf(buf, sizeof buf, \"%.2f\", v);\n    return buf;\n}\n\nvoid printReport(const Stock& stock)\n{\n    std::vector<Item> sorted = stock.items();\n    std::sort(sorted.begin(), sorted.end(), [](const Item& a, const Item& b) { return a.count < b.count; });\n    for (const auto& item : sorted) {\n        std::string line = item.code + \"  \" + std::to_string(item.count) + \"  \" + money(item.price);\n        const char* text = line.c_str();\n        std::printf(\"%s\\n\", text);\n    }\n    std::vector<double> prices;\n    for (const auto& item : sorted) {\n        prices.push_back(item.price);\n    }\n    double total = std::accumulate(prices.begin(), prices.end(), 0.0);\n    std::printf(\"price total %s\\n\", money(total).c_str());\n    std::vector<int> counts;\n    for (const auto& item : sorted) {\n        counts.push_back(item.count);\n    }\n    int pieces = std::accumulate(counts.begin(), counts.end(), 0);\n    std::string label = std::to_string(pieces) + \" pieces\";\n    std::string_view shown = label;\n    std::printf(\"%.*s\\n\", static_cast<int>(shown.size()), shown.data());\n}\n\n// Biggest prices first; equal prices keep their order.\nstd::vector<double> topPrices(std::vector<double> prices, size_t n)\n{\n    std::stable_sort(prices.begin(), prices.end(), [](double a, double b) { return a > b; });\n    if (prices.size() > n) {\n        prices.resize(n);\n    }\n    return prices;\n}\n\n// The last few lines of the report, for the screen at the door.\nstd::string footer(const std::vector<std::string>& lines)\n{\n    std::string out;\n    if (!lines.empty()) {\n        for (size_t i = 0; i < lines.size() - 1; ++i) {\n            out += lines[i] + \" | \";\n        }\n        out += lines.back();\n    }\n    return out;\n}\n",
 "src/sessions.cpp": "// Logged-in packing stations and their open sessions.\n#include <cstdio>\n#include <map>\n#include <string>\n#include <thread>\n#include <utility>\n#include <vector>\n\nclass Station {\npublic:\n    explicit Station(std::string name) : name_(std::move(name)), printer_([] {}) {}\n    ~Station()\n    {\n        if (printer_.joinable()) {\n            printer_.join();\n        }\n    }\n    const std::string& name() const { return name_; }\n\nprivate:\n    std::string name_;\n    std::thread printer_;\n};\n\n// Sessions idle for too long are closed.\nint closeIdle(std::map<int, int>& idleMinutes, int limit)\n{\n    int closed = 0;\n    auto it = idleMinutes.begin();\n    while (it != idleMinutes.end()) {\n        if (it->second > limit) {\n            it = idleMinutes.erase(it);\n            ++closed;\n        } else {\n            ++it;\n        }\n    }\n    return closed;\n}\n\n// Adds the stations' names to the shift list and returns the first new one.\nstd::string addShift(std::vector<std::string>& shift, const std::vector<Station>& stations)\n{\n    size_t first = shift.size();\n    for (const auto& st : stations) {\n        shift.push_back(st.name());\n    }\n    auto it = shift.begin() + static_cast<long>(first);\n    return it == shift.end() ? std::string() : *it;\n}\n\n// The badge text is rebuilt for every scan; the old text is handed back first.\nchar* badgeText(char* old, const std::string& who)\n{\n    delete[] old;\n    char* text = new char[who.size() + 1];\n    std::snprintf(text, who.size() + 1, \"%s\", who.c_str());\n    if (who.size() < 2) {\n        delete[] text;\n        text = new char[8];\n        std::snprintf(text, 8, \"%s\", \"guest\");\n    }\n    return text;\n}\n\n// Waiting counts per station: only stations that already have a count are raised.\nvoid raiseWaiting(std::map<std::string, int>& waiting, const std::vector<std::string>& names)\n{\n    for (const auto& n : names) {\n        if (waiting.count(n) && waiting[n] < 99) {\n            waiting[n] += 1;\n        }\n    }\n}\n\n// Old exports are deleted from disk when a shift ends.\nint clearExport(const char* path)\n{\n    return std::remove(path);\n}\n\n// The queue is handed to the next shift; this station starts a new one.\nstd::vector<std::string> handOver(std::vector<std::string>& queue)\n{\n    std::vector<std::string> next = std::move(queue);\n    queue = {};\n    queue.push_back(\"start\");\n    return next;\n}\n",
 "src/stock.cpp": "#include \"stock.hpp\"\n\n#include <algorithm>\n#include <numeric>\n\nvoid Stock::add(const Item& item)\n{\n    items_.push_back(item);\n    seen_[item.code] += 1;\n}\n\n// Items that ran out are taken off the list.\nvoid Stock::dropEmpty()\n{\n    for (auto it = items_.begin(); it != items_.end();) {\n        if (it->count == 0) {\n            it = items_.erase(it);\n        } else {\n            ++it;\n        }\n    }\n}\n\nvoid Stock::dropCode(const std::string& code)\n{\n    items_.erase(std::remove_if(items_.begin(), items_.end(), [&](const Item& i) { return i.code == code; }), items_.end());\n}\n\n// A delivery brings `amount` more of each listed code; unknown codes become new items.\nvoid Stock::restock(const std::vector<std::string>& codes, int amount)\n{\n    std::vector<Item> fresh;\n    for (const auto& code : codes) {\n        bool found = false;\n        for (auto& item : items_) {\n            if (item.code == code) {\n                item.count += amount;\n                found = true;\n            }\n        }\n        if (!found) {\n            fresh.push_back(Item{code, code, amount, 0.0});\n        }\n    }\n    for (const auto& item : fresh) {\n        items_.push_back(item);\n    }\n}\n\nint Stock::countOf(const std::string& code) const\n{\n    for (size_t i = 0; i < items_.size(); ++i) {\n        if (items_[i].code == code) {\n            return items_[i].count;\n        }\n    }\n    return 0;\n}\n\nbool Stock::known(const std::string& code) const\n{\n    return seen_.count(code) > 0;\n}\n\ndouble Stock::value() const\n{\n    std::vector<double> parts;\n    for (const auto& item : items_) {\n        parts.push_back(item.count * item.price);\n    }\n    return std::accumulate(parts.begin(), parts.end(), 0.0);\n}\n",
 "src/stock.hpp": "// Stock kept by the depot: every item has a code, a name, a count and a price.\n#pragma once\n#include <map>\n#include <string>\n#include <vector>\n\nstruct Item {\n    std::string code;\n    std::string name;\n    int count = 0;\n    double price = 0.0;\n};\n\nclass Stock {\npublic:\n    void add(const Item& item);\n    void dropEmpty();\n    void dropCode(const std::string& code);\n    void restock(const std::vector<std::string>& codes, int amount);\n    int countOf(const std::string& code) const;\n    bool known(const std::string& code) const;\n    double value() const;\n    const std::vector<Item>& items() const { return items_; }\n    std::vector<Item>& items() { return items_; }\n\nprivate:\n    std::vector<Item> items_;\n    std::map<std::string, int> seen_;\n};\n",
 "src/vehicles.cpp": "#include \"vehicles.hpp\"\n\nint fleetCapacity()\n{\n    std::vector<std::unique_ptr<Vehicle>> fleet;\n    auto van = std::make_unique<Van>();\n    van->addStop(\"depot\");\n    fleet.push_back(std::move(van));\n    fleet.push_back(std::make_unique<Bike>());\n    int total = fleet.front()->capacity();\n    for (size_t i = 1; i < fleet.size(); ++i) {\n        total += fleet[i]->capacity();\n    }\n    Vehicle* spare = new Van();\n    total += spare->capacity();\n    delete spare;\n    return total;\n}\n",
 "src/vehicles.hpp": "// Delivery vehicles. A van and a bike share one interface.\n#pragma once\n#include <memory>\n#include <string>\n#include <vector>\n\nclass Vehicle {\npublic:\n    virtual ~Vehicle() = default;\n    virtual int capacity() const = 0;\n    virtual std::string name() const = 0;\n};\n\nclass Van : public Vehicle {\npublic:\n    Van() : stops_(new std::vector<std::string>()) {}\n    ~Van() override { delete stops_; }\n    int capacity() const override { return 40; }\n    std::string name() const override { return \"van\"; }\n    void addStop(const std::string& s) { stops_->push_back(s); }\n\nprivate:\n    std::vector<std::string>* stops_;\n};\n\nclass Bike final : public Vehicle {\npublic:\n    int capacity() const override { return 4; }\n    std::string name() const override { return \"bike\"; }\n};\n\nint fleetCapacity();\n",
 "src/workers.cpp": "// Background work: labels are printed while the next order is picked.\n#include <atomic>\n#include <thread>\n#include <vector>\n\nstatic std::atomic<int> printed{0};\n\nstatic void printLabel(int id)\n{\n    printed += id > 0 ? 1 : 0;\n}\n\nint printBatch(int count)\n{\n    std::vector<std::thread> crew;\n    for (int i = 0; i < count; ++i) {\n        crew.emplace_back(printLabel, i + 1);\n    }\n    for (auto& t : crew) {\n        t.join();\n    }\n    return printed.load();\n}\n\nint printOne(int id)\n{\n    std::thread worker(printLabel, id);\n    worker.join();\n    return printed.load();\n}\n"
}

# (file, text on the bug line, what is wrong, which occurrence of that text)
TRUTH = [
 [
  "src/stock.cpp",
  "items_.erase(it);",
  "erase(it) in an iterator loop, then ++it on the dead iterator",
  1
 ],
 [
  "src/stock.cpp",
  "std::remove_if(items_.begin()",
  "std::remove_if without erase: nothing is really removed",
  1
 ],
 [
  "src/stock.cpp",
  "i <= items_.size()",
  "i <= size(): items_[size()] is read",
  1
 ],
 [
  "src/stock.cpp",
  "std::accumulate(parts.begin(), parts.end(), 0)",
  "accumulate of doubles started from int 0: the stock value loses its cents",
  1
 ],
 [
  "src/orders.cpp",
  "    header += ",
  "reference to lines.front() used after push_back moved the vector",
  1
 ],
 [
  "src/orders.cpp",
  "i < codes.size() - 1",
  "codes.size() - 1 on an empty list is huge",
  1
 ],
 [
  "src/orders.cpp",
  "note += \" (\" + draft",
  "draft read after std::move(draft)",
  1
 ],
 [
  "src/orders.cpp",
  "codes.push_back(code.substr(4));",
  "push_back into the vector the range-for is walking over",
  1
 ],
 [
  "src/orders.cpp",
  "counts.erase(code);",
  "erase from the map the range-for is walking over",
  1
 ],
 [
  "src/orders.cpp",
  "if (counts[code] > 10)",
  "map[code] in a check silently inserts the code",
  1
 ],
 [
  "src/report.cpp",
  "const char* text = (item.code",
  "c_str() of a temporary string, printed after it died",
  1
 ],
 [
  "src/report.cpp",
  "std::string_view shown = std::to_string(pieces)",
  "string_view of a temporary string",
  1
 ],
 [
  "src/report.cpp",
  "return a.count <= b.count;",
  "sort comparator with <=: true for equal items",
  1
 ],
 [
  "src/report.cpp",
  "return a >= b;",
  "stable_sort comparator with >=",
  1
 ],
 [
  "src/report.cpp",
  "double total = std::accumulate(prices.begin()",
  "accumulate of prices started from int 0",
  1
 ],
 [
  "src/report.cpp",
  "i < lines.size() - 1",
  "lines.size() - 1 with no empty check",
  1
 ],
 [
  "src/vehicles.cpp",
  "int total = van->capacity();",
  "van used after std::move(van): a null pointer",
  1
 ],
 [
  "src/workers.cpp",
  "std::thread worker(printLabel, id);",
  "thread never joined: std::terminate",
  1
 ],
 [
  "src/vehicles.hpp",
  "class Vehicle {",
  "base class without a virtual destructor, deleted through Vehicle*",
  1
 ],
 [
  "src/vehicles.hpp",
  "class Van : public Vehicle {",
  "Van gets stops_ with new and has no destructor",
  1
 ],
 [
  "src/cache.hpp",
  "class LabelCache {",
  "LabelCache gets data_ with new[] and has no destructor",
  1
 ],
 [
  "src/raw.cpp",
  "delete copy;",
  "new[] given back with delete",
  1
 ],
 [
  "src/raw.cpp",
  "delete[] widths;",
  "malloc given back with delete[]",
  1
 ],
 [
  "src/legacy_io.c",
  "DIR *dir = opendir(path);",
  "opendir never closed",
  1
 ],
 [
  "src/legacy_io.c",
  "int s = socket(",
  "socket never closed",
  1
 ],
 [
  "src/legacy_io.c",
  "line = strdup(names[i]);",
  "strdup on every turn, never freed",
  1
 ],
 [
  "src/sessions.cpp",
  "idleMinutes.erase(it);",
  "while loop: erase(it) then ++it on the dead iterator",
  1
 ],
 [
  "src/sessions.cpp",
  "it += static_cast<long>(first);",
  "iterator taken before push_back, used after",
  1
 ],
 [
  "src/sessions.cpp",
  "text = new char[8];",
  "text gets new[] memory while still holding the first block",
  1
 ],
 [
  "src/sessions.cpp",
  "if (waiting[n] < 99)",
  "waiting[n] in a check adds every unknown station",
  1
 ],
 [
  "src/sessions.cpp",
  "queue.push_back(\"start\");",
  "queue used after std::move(queue) without being reset",
  1
 ],
 [
  "src/legacy_io.c",
  "t = strdup(fallback);",
  "t gets new memory while still holding the first strdup",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "bool carWaiting = false;",
  "carWaiting is set by the interrupt but is not volatile",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "Serial.println(\"car!\");",
  "Serial.println inside the interrupt",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "logEvent(\"second\");",
  "the timer interrupt calls logEvent(), which prints to Serial",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "delay(1);",
  "delay() inside the timer interrupt",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "int bootTime = millis();",
  "int bootTime = millis() on an Uno: only 32 seconds",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "while (digitalRead(SENSOR_PIN) == LOW);",
  "waits for the sensor pin with no time limit",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "if (millis() > gateOpenedAt + 5000) {",
  "millis() > gateOpenedAt + 5000 breaks when millis() rolls over",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "if (carsCounted % 10 == 0 && lastEdge) {",
  "4-byte carsCounted read while the interrupt can change it halfway",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "if (ticks >= 100) {",
  "2-byte ticks read while the timer interrupt can change it halfway",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "String status = \"cars: \";",
  "String built on every turn of loop() on a 2 KB Uno",
  1
 ],
 [
  "firmware/rain/rain.ino",
  "String msg = \"tick\";",
  "String built inside the timer interrupt",
  1
 ],
 [
  "firmware/rain/rain.ino",
  "while (WiFi.status() != WL_CONNECTED) {",
  "waits for WiFi with no time limit",
  1
 ],
 [
  "firmware/rain/rain.ino",
  "while (!rainFlag);",
  "waits for the rain flag with no time limit",
  1
 ],
 [
  "firmware/rain/rain.ino",
  "uint64_t total = rainTicks;",
  "8-byte rainTicks read on a 32-bit chip while the interrupt can change it halfway",
  1
 ],
 [
  "firmware/rain/rain.ino",
  "if (micros() >= lastSend + 1000000) {",
  "micros() >= lastSend + 1000000 breaks when micros() rolls over",
  1
 ]
]

def write(root, files):
    for rel, text in files.items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def scan(root):
    subprocess.run([sys.executable, str(HERE / "arachnid.py"), "scan", str(root)], capture_output=True, text=True, errors="replace", timeout=900)
    ents = []
    for ln in (LEDGER.read_text("utf-8", "replace").splitlines() if LEDGER.exists() else []):
        try:
            ents.append(json.loads(ln))
        except ValueError:
            pass
    return ents


def compiled(root, sanitize):
    """Builds the depot; with sanitize, also runs it under AddressSanitizer + LeakSanitizer. None = no compiler here."""
    if not shutil.which("g++") or not shutil.which("gcc"):
        return None
    src = Path(root) / "src"
    flags = ["-fsanitize=address,undefined"] if sanitize else []
    obj = Path(root) / "legacy_io.o"
    exe = Path(root) / "depot"
    a = subprocess.run(["gcc", "-std=gnu99", "-Wall", "-Wextra", "-c", str(src / "legacy_io.c"), "-o", str(obj)] + flags,
                       capture_output=True, text=True)
    b = subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra"] + [str(p) for p in sorted(src.glob("*.cpp"))] + [str(obj), "-o", str(exe),
                       "-lpthread"] + flags, capture_output=True, text=True) if a.returncode == 0 else a
    if b.returncode != 0:
        return "does not compile: " + (b.stderr or a.stderr)[:300]
    if not sanitize:
        return "ok"
    r = subprocess.run([str(exe)], capture_output=True, text=True, cwd=root, timeout=60,
                       env=dict(os.environ, ASAN_OPTIONS="detect_leaks=1", UBSAN_OPTIONS="halt_on_error=1"))
    return "ok" if r.returncode == 0 else "sanitizer error: " + r.stderr[:300]


def main():
    tmp = Path(tempfile.mkdtemp(prefix="arachnid-brutal-"))
    keep = tmp / "reports-backup"
    if (HERE / "reports").exists():
        shutil.copytree(HERE / "reports", keep)
    try:
        write(tmp / "shop", SHOP)
        write(tmp / "clean", CLEAN)
        build = compiled(tmp / "shop", False), compiled(tmp / "clean", True)
        ents = scan(tmp / "shop")
        caught = 0
        print("HIDDEN BUGS (each must be found on its exact line)")
        for f, needle, what, nth in TRUTH:
            line = [i for i, l in enumerate(SHOP[f].splitlines(), 1) if needle in l][nth - 1]
            hits = [e for e in ents if e["file"].replace(chr(92), "/").endswith(f) and int(e.get("line") or 0) == line]
            caught += bool(hits)
            print("  %-6s %-26s %3d  %s" % ("FOUND" if hits else "MISSED", f, line, what))
        # shorter-code suggestions (slim) are not bug reports: they have their own brutal test (qa_slim_brutal.py)
        noise = [e for e in scan(tmp / "clean") if e.get("tool") != "slim"]
        print("\nCLEAN TWIN (must stay completely quiet)")
        for e in noise:
            print("  FALSE ALARM  [%s] %s:%s %s" % (e["tool"], e["file"], e.get("line"), e["what"][:100]))
        print("  %d finding(s)" % len(noise))
        print("\nCOMPILER CHECK")
        if build[0] is None:
            print("  skipped (g++ / gcc not installed)")
        else:
            print("  buggy twin: %s\n  clean twin under AddressSanitizer + LeakSanitizer: %s" % build)
        build_ok = build[0] is None or (build[0] == "ok" and build[1] == "ok")
        print("\nBRUTAL C++ SCORE: %d of %d hidden bugs found, %d false alarm(s) on the clean twin%s"
              % (caught, len(TRUTH), len(noise), "" if build_ok else " - BUILD PROBLEM"))
        return 0 if caught == len(TRUTH) and not noise and build_ok else 1
    finally:
        if keep.exists():
            shutil.rmtree(HERE / "reports", ignore_errors=True)
            shutil.copytree(keep, HERE / "reports", dirs_exist_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
