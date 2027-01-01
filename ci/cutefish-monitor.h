// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "fileutil.h"
#include "luminux_request.h"
#include "metrics.h"
#include "processrecord.h"

#include <algorithm>
#include <ctime>
#include <optional>

namespace luminux {

inline bool digits(std::string_view text)
{
    return !text.empty() && text.find_first_not_of("0123456789") == text.npos;
}

// Android often hides /sys/class/net and /sys/block. Never infer
// partitions, dm-crypt, loop, zram, VPNs or stacked cellular links as
// independent hardware. Keep the original Linux detection too.
inline bool networkLink(std::string_view name)
{
    for (std::string_view prefix : {"wlan", "eth", "rmnet_data", "rmnet", "ccmni"})
        if (name.starts_with(prefix) && digits(name.substr(prefix.size())))
            return true;
    return false;
}

inline bool wholeDisk(std::string_view name)
{
    if (name.starts_with("sd") || name.starts_with("vd"))
        return name.size() > 2 && name.substr(2).find_first_not_of("abcdefghijklmnopqrstuvwxyz") == name.npos;
    if (name.starts_with("mmcblk"))
        return digits(name.substr(6));
    if (!name.starts_with("nvme"))
        return false;
    const size_t n = name.find('n', 4);
    return n != name.npos && digits(name.substr(4, n - 4)) && digits(name.substr(n + 1));
}

inline void diskScope(Metrics& metrics, const std::vector<ProcessRecord>& processes)
{
    if (!metrics.disks.empty()) {
        metrics.diskSource = "Device storage";
        return;
    }
    // ProcReader already differences matching PID + start time pairs.
    // Do not mix process I/O with block totals or count rchar/wchar (pipes etc.).
    for (const auto& process : processes) {
        if (!process.ioAvailable || process.kernelThread)
            continue;
        metrics.diskSource = "Visible processes";
        metrics.diskRead += process.readRate;
        metrics.diskWrite += process.writeRate;
    }
}

// Status is in guest-writable /tmp. A link, pipe, malformed or stale
// record must never hang the sampling thread or be mistaken for zero.
inline std::string readCounter(const std::string& path)
{
    const int fd = open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0)
        return {};
    struct stat st {};
    char bytes[160];
    const ssize_t n = fstat(fd, &st) == 0 && S_ISREG(st.st_mode) ? read(fd, bytes, sizeof(bytes)) : -1;
    close(fd);
    return n > 0 && size_t(n) < sizeof(bytes) ? std::string(trimmed({bytes, size_t(n)})) : std::string();
}

struct Sample {
    uint64_t time = 0, rx = 0, tx = 0;
    std::string scope, model;
};

inline Sample parseSample(std::string_view record, uint64_t now)
{
    const auto fields = splitFields(record);
    Sample value;
    if (fields.size() != 6 || fields[0] != "v1" || !parseNumber(fields[1], &value.time)
        || value.time > now || now - value.time > 6000)
        return {};
    if (fields[2] == "device" || fields[2] == "uid") {
        if (!parseNumber(fields[3], &value.rx) || !parseNumber(fields[4], &value.tx)
            || value.rx > INT64_MAX || value.tx > INT64_MAX)
            return {};
        value.scope = fields[2];
    } else if (fields[2] != "none" || fields[3] != "-1" || fields[4] != "-1") {
        return {};
    }
    const auto model = fields[5];
    if (model != "unknown") {
        const size_t separator = model.find('_');
        if (!(model.starts_with("Xclipse_") || model.starts_with("Adreno_"))
            || (model.size() != separator + 4 && model.size() != separator + 5)
            || !digits(model.substr(separator + 1)))
            return {};
        value.model = model;
        value.model[separator] = ' ';
    }
    return value;
}

inline uint64_t bootMs()
{
    timespec ts {};
    clock_gettime(CLOCK_BOOTTIME, &ts);
    return uint64_t(ts.tv_sec) * 1000 + ts.tv_nsec / 1000000;
}

inline Sample hostSample(uint64_t requested)
{
    // The request was sent before process enumeration. Allow a short
    // grace period on the sampler thread for Android's atomic rename.
    Sample sample;
    for (int attempt = 0; attempt < 9; ++attempt) {
        if (attempt)
            usleep(5000);
        const auto record = readCounter("/tmp/luminux-monitor");
        sample = parseSample(record, bootMs());
        if (!requested || sample.time >= requested)
            break;
    }
    return sample;
}

inline void network(Metrics& metrics, const Sample& current, Sample& previous)
{
    if (std::any_of(metrics.interfaces.begin(), metrics.interfaces.end(),
                    [](const auto& link) { return link.physical; }))
        metrics.networkSource = "Network interfaces";
    if (current.scope.empty() || current.time <= previous.time) {
        if (current.scope.empty())
            previous = {};
        return;
    }
    metrics.networkSource = current.scope == "device" ? "Android device" : "Luminux UID";
    metrics.received = current.rx;
    metrics.sent = current.tx;
    // Never add the host totals to interface counters. Rebaseline on a
    // source change, reset, or missed interval instead of drawing a spike.
    metrics.networkReady = previous.scope == current.scope && current.time - previous.time <= 12000
        && current.rx >= previous.rx && current.tx >= previous.tx;
    const double seconds = (current.time - previous.time) / 1000.0;
    metrics.download = metrics.networkReady ? byteRate(current.rx, previous.rx, seconds) : 0;
    metrics.upload = metrics.networkReady ? byteRate(current.tx, previous.tx, seconds) : 0;
    previous = current;
}

inline std::optional<uint64_t> gpuMemory(std::string_view memory)
{
    for (auto line : split(memory, '\n')) {
        if (!line.starts_with("GpuTotal:"))
            continue;
        auto parts = splitFields(line);
        uint64_t kb;
        if (parts.size() == 3 && parts[2] == "kB" && parseNumber(parts[1], &kb) && kb <= UINT64_MAX / 1024)
            return kb * 1024;
    }
    return {};
}

// Exynos SGPU prints the integer millidegree remainder with "%-3d",
// so "42.5  " is 42005 m°C. This is not a generic floating-point field.
inline std::optional<double> sgpuTemperature(std::string_view text)
{
    auto parts = split(trimmed(text), '.');
    uint64_t whole, fraction = 0;
    if (parts.empty() || parts.size() > 2 || !parseNumber(parts[0], &whole) || whole > 150
        || (parts.size() == 2 && (parts[1].size() > 3 || !parseNumber(parts[1], &fraction))))
        return {};
    return whole + fraction / 1000.0;
}

inline void mobileGpu(Metrics& metrics, const std::string& model, std::string_view memory,
                      const std::string& prefix = "/dev/luminux-")
{
    if (!metrics.gpus.empty())
        return;
    Gpu gpu;
    gpu.id = "android";
    gpu.active = true;
    auto busy = readCounter(prefix + "gpu-busy");
    auto clock = readCounter(prefix + "gpu-khz");
    const auto temperature = sgpuTemperature(readCounter(prefix + "gpu-tmu"));
    const bool sgpu = !busy.empty() || !clock.empty() || temperature.has_value();
    bool kgsl = false;
    if (!sgpu) {
        busy = readCounter(prefix + "kgsl-busy");
        clock = readCounter(prefix + "kgsl-hz");
        kgsl = !busy.empty() || !clock.empty();
        if (busy.ends_with('%'))
            busy.pop_back();
    }
    gpu.name = !model.empty() ? model : sgpu ? "Samsung Xclipse" : kgsl ? "Adreno" : "Android GPU";
    gpu.driver = sgpu ? "SGPU" : kgsl ? "KGSL" : "";
    uint64_t count;
    if (parseNumber(busy, &count) && count <= 100) {
        gpu.hasBusy = true;
        gpu.busy = int(count);
    }
    const uint64_t units = sgpu ? 1000 : 1000000;
    if (parseNumber(clock, &count) && count <= 5000 * units) {
        gpu.hasFrequency = true;
        gpu.frequency = double(count) / units;
    }
    if (temperature) {
        gpu.hasTemperature = true;
        gpu.temperature = *temperature;
    }
    // GpuTotal is allocated shared RAM, not the size of a VRAM heap.
    if (auto shared = gpuMemory(memory)) {
        gpu.hasShared = true;
        gpu.sharedBytes = *shared;
    }
    metrics.gpuName = gpu.name;
    metrics.gpuAvailable = true;
    metrics.gpuHasBusy = gpu.hasBusy;
    metrics.gpuPercent = gpu.busy;
    metrics.gpuHasTemperature = gpu.hasTemperature;
    metrics.gpuTemperature = temperature.value_or(0);
    metrics.gpus.push_back(std::move(gpu));
}

} // namespace luminux
