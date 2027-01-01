// SPDX-License-Identifier: GPL-3.0-or-later
#include "diskreader.h"
#include "gpureader.h"
#include "networkreader.h"
#include "luminux_monitor.h"

#include <cassert>
#include <filesystem>
#include <fstream>
#include <iostream>

int main()
{
    using namespace luminux;
    namespace fs = std::filesystem;
    char root[] = "/tmp/monitor-test-XXXXXX";
    assert(mkdtemp(root));
    const std::string proc = root;
    fs::create_directory(proc + "/net");
    const std::string sys = proc + "/no-sysfs";
    DiskReader disks(proc, sys);
    NetworkReader links(proc, sys);
    auto fixture = [&](unsigned step) {
        std::ofstream dev(proc + "/net/dev"), blocks(proc + "/diskstats");
        for (auto name : {"lo", "wlan0", "rmnet_data1", "rmnet_ipa0", "tun0", "veth0"})
            dev << name << ": " << (100 + 2048 * step) << " 0 0 0 0 0 0 0 "
                << (200 + 512 * step) << " 0 0 0 0 0 0 0\n";
        for (auto name : {"sda", "sda1", "mmcblk1", "mmcblk1p1", "mmcblk0boot0",
                          "dm-0", "loop0", "zram0", "nvme0n1", "nvme0n1p2"})
            blocks << "8 0 " << name << " 2 0 " << (60 + step * 8)
                   << " 0 10 0 " << (70 + step * 4) << " 0 0 0 0\n";
        blocks << "8 0 sdb 2 0 bad 0 10 0 10 0 0 0 0\n";
    };
    Metrics m;
    fixture(0);
    disks.sample(&m, 0);
    links.sample(&m, 0);
    assert(m.disks.size() == 3 && !m.diskRead && !m.download);
    fixture(1);
    disks.sample(&m, 2);
    links.sample(&m, 2);
    diskScope(m, {});
    assert(m.diskRead == 6144 && m.diskWrite == 3072 && m.diskSource == "Device storage");
    assert(m.download == 2048 && m.upload == 512);
    fixture(0);
    disks.sample(&m, 2);
    assert(!m.diskRead && !m.diskWrite);
    fs::remove(proc + "/diskstats");
    m = {};
    disks.sample(&m, 1);
    diskScope(m, {ProcessRecord()});
    assert(m.diskSource.empty());
    ProcessRecord p;
    p.ioAvailable = true;
    p.readRate = 12;
    p.writeRate = 34;
    diskScope(m, {p, p});
    assert(m.diskSource == "Visible processes" && m.diskRead == 24 && m.diskWrite == 68);

    Sample previous;
    auto poll = [&](std::string_view text) {
        m = {};
        network(m, parseSample(text, 7000), previous);
    };
    poll("v1 1000 device 5000000000 990 Xclipse_940");
    assert(!m.networkRate() && m.received == 5000000000 && previous.model == "Xclipse 940");
    poll("v1 3000 device 5000002000 1000 Xclipse_940");
    assert(m.networkRate() && m.download == 1000 && m.upload == 5);
    poll("v1 4000 device 5000002000 1000 Xclipse_940");
    assert(m.networkRate() && !m.download && !m.upload);
    poll("v1 4000 device 5000002000 1000 Xclipse_940");
    assert(!m.networkRate());
    poll("v1 5000 device 0 0 unknown");
    assert(!m.networkRate());
    poll("v1 6000 uid 1234 99 Adreno_650");
    assert(!m.networkRate() && previous.model == "Adreno 650");
    poll("v1 7000 uid 1235 109 Adreno_650");
    assert(m.networkRate() && m.download == 1 && m.upload == 10);
    for (auto record : {"v1 999 uid 2000 0 unknown", "v1 7001 device 0 0 unknown",
                        "v1 7000 device -1 0 unknown", "v2 7000 device 0 0 unknown",
                        "v1 7000 uid 0 0 Xclipse_abc", "v1 7000 device 0 0 unknown extra"})
        assert(!parseSample(record, 7000).time);
    assert(parseSample("v1 7000 none -1 -1 Xclipse_940", 7000).model == "Xclipse 940");

    for (auto record : {"v2 999 device 17 53 unknown 50 500000 40000 1024",
                        "v2 7001 device 17 53 unknown 50 500000 40000 1024",
                        "v2 7000 none 17 53 unknown 50 500000 40000 1024",
                        "v2 7000 uid -1 53 unknown 50 500000 40000 1024",
                        "v2 7000 device 17 53 unknown 50 500000 40000",
                        "v2 7000 device 17 53 unknown 50 500000 40000 1024 extra",
                        "v1 7000 device 17 53 Mali-G57_MC2"})
        assert(!parseSample(record, 7000).time);
    previous = {};
    poll("v2 6000 device 10 20 unknown -1 -1 -1 -1");
    assert(!m.networkRate() && previous.model.empty() && !previous.busyPercent && !previous.clockKHz
        && !previous.tempMilliC && !previous.allocatedBytes);
    poll("v2 7000 device 40 60 <bad> 101 5000001 150001 1099511627777");
    assert(m.networkRate() && m.download == 30 && m.upload == 40 && previous.model.empty());
    assert(!previous.busyPercent && !previous.clockKHz && !previous.tempMilliC && !previous.allocatedBytes);
    const auto partial = parseSample("v2 7000 uid 0 0 Adreno_650 0 invalid 0 18446744073709551616", 7000);
    assert(partial.busyPercent == 0 && !partial.clockKHz && !partial.tempMilliC && !partial.allocatedBytes);
    const auto limit = parseSample("v2 7000 device 0 0 PowerVR_Rogue_GE8320 100 5000000 150000 1099511627776", 7000);
    assert(limit.model == "PowerVR Rogue GE8320" && limit.busyPercent == 100 && limit.clockKHz == 5000000
        && limit.tempMilliC == 150000 && limit.allocatedBytes == maxGpuBytes);
    const auto longName = parseSample("v2 7000 uid 1 2 " + std::string(41, 'A') + " 0 0 1 0", 7000);
    assert(longName.model.empty() && longName.scope == "uid" && longName.busyPercent == 0
        && longName.clockKHz == 0 && longName.tempMilliC == 1 && longName.allocatedBytes == 0);

    const std::string prefix = proc + "/luminux-";
    const auto gpu = [&](const std::string& mem = "", const Sample& host = {}) {
        Metrics metrics;
        mobileGpu(metrics, host, mem, prefix);
        assert(metrics.gpuAvailable && metrics.gpuName == metrics.gpus.at(0).name);
        assert(metrics.gpuHasBusy == metrics.gpus.at(0).hasBusy && metrics.gpuPercent == metrics.gpus.at(0).busy);
        assert(metrics.gpuHasTemperature == metrics.gpus.at(0).hasTemperature);
        if (metrics.gpuHasTemperature)
            assert(metrics.gpuTemperature == metrics.gpus.at(0).temperature);
        return metrics.gpus.at(0);
    };
    const auto missing = gpu();
    assert(!missing.hasBusy && !missing.hasFrequency && !missing.hasShared && !missing.hasTemperature);
    const auto host = parseSample("v2 7000 none -1 -1 Mali-G57_MC2 28 875500 43625 65536", 7000);
    const auto mali = gpu("", host);
    assert(mali.name == "Mali-G57 MC2" && mali.id == "android" && mali.driver.empty());
    assert(mali.hasBusy && mali.busy == 28 && mali.hasFrequency && mali.frequency == 875.5);
    assert(mali.hasTemperature && mali.temperature == 43.625 && mali.hasShared && mali.sharedBytes == 65536);
    Metrics native;
    native.gpus.emplace_back().id = "card0";
    mobileGpu(native, host, "", prefix);
    assert(native.gpus.size() == 1 && native.gpus.front().id == "card0" && !native.gpus.front().hasBusy);
    std::ofstream(prefix + "gpu-busy") << "37\n";
    std::ofstream(prefix + "gpu-khz") << "1095000\n";
    std::ofstream(prefix + "gpu-tmu") << "42.5  \n";
    const auto x = gpu("MemTotal: 8000000 kB\nGpuTotal: 1024 kB\n");
    assert(x.hasBusy && x.busy == 37 && x.hasFrequency && x.frequency == 1095);
    assert(x.hasTemperature && x.temperature == 42.005 && x.hasShared && x.sharedBytes == 1048576 && !x.hasVram);
    assert(x.name == "Android GPU" && x.driver.empty());
    const auto preferred = gpu("GpuTotal: 1024 kB\n", host);
    assert(preferred.busy == 28 && preferred.frequency == 875.5 && preferred.temperature == 43.625);
    assert(preferred.sharedBytes == 1048576 && !preferred.hasVram);
    assert(gpu("GpuTotal: 0 kB\n", host).sharedBytes == 0);
    const auto fallback = gpu("", parseSample("v2 7000 none -1 -1 Xclipse_940 0 -1 -1 0", 7000));
    assert(fallback.name == "Xclipse 940" && fallback.hasBusy && !fallback.busy && fallback.frequency == 1095);
    assert(fallback.hasTemperature && fallback.temperature == 42.005 && fallback.hasShared && !fallback.sharedBytes);
    std::ofstream(prefix + "gpu-busy") << "0";
    std::ofstream(prefix + "gpu-khz") << "0";
    assert(gpu().hasBusy && !gpu().busy && gpu().hasFrequency && !gpu().frequency);
    std::ofstream(prefix + "gpu-busy") << "101";
    std::ofstream(prefix + "gpu-khz") << "bad";
    std::ofstream(prefix + "gpu-tmu") << "no sensor";
    assert(!gpu().hasBusy && !gpu().hasFrequency && !gpu().hasTemperature && !gpu("GpuTotal: 20 MB").hasShared);
    for (auto name : {"gpu-busy", "gpu-khz", "gpu-tmu"})
        fs::remove(prefix + name);
    std::ofstream(prefix + "kgsl-busy") << "57 %\n";
    std::ofstream(prefix + "kgsl-hz") << "587000000\n";
    const auto a = gpu();
    assert(a.hasBusy && a.busy == 57 && a.hasFrequency && a.frequency == 587 && !a.hasTemperature);
    const auto mixed = gpu("", partial);
    assert(mixed.name == "Adreno 650" && mixed.hasBusy && !mixed.busy && mixed.frequency == 587 && !mixed.hasTemperature);
    fs::create_symlink(prefix + "kgsl-hz", prefix + "link");
    assert(mkfifo((prefix + "fifo").c_str(), 0600) == 0);
    assert(readCounter(prefix + "link").empty() && readCounter(prefix + "fifo").empty());

    // No sysfs. The same client opened twice counts only once.
    GpuReader drm(proc, sys);
    p.pid = 17;
    p.uid = getuid();
    p.startTicks = 12;
    const std::string node = "/dev/dri/renderD128", path = proc + "/17/";
    fs::create_directories(path + "fd");
    fs::create_directory(path + "fdinfo");
    for (auto fd : {"7", "8"})
        fs::create_symlink(node, path + "fd/" + fd);
    auto activity = [&](std::string details, bool enabled = true) {
        for (auto fd : {"7", "8"})
            std::ofstream(path + "fdinfo/" + fd) << details;
        Metrics sample;
        sample.gpus.emplace_back().id = "android";
        drm.visibleClients(sample, {p}, 2.0, enabled ? node : "");
        assert(sample.gpuHasBusy == sample.gpus.front().clientBusy);
        assert(sample.gpuPercent == sample.gpus.front().busy);
        return sample.gpuHasBusy ? sample.gpuPercent : -1.;
    };
    const std::string ns = "drm-client-id: 5\ndrm-engine-render: ";
    assert(activity(ns + "100 ns") == -1);
    assert(activity(ns + "500000100 ns") == 25);
    assert(activity(ns + "500000100 ns") == 0);
    assert(activity(ns + "100 ns") == -1);
    assert(activity(ns + "100 ns", false) == -1);
    assert(activity(ns + "1000 ns") == -1);
    Metrics device;
    device.gpus.emplace_back().id = "android";
    device.gpuHasBusy = device.gpus.front().hasBusy = true;
    drm.visibleClients(device, {p}, 2.0, node);
    assert(!device.gpus.front().clientBusy && device.gpuHasBusy && !device.gpuPercent);
    assert(activity(ns + "2000 ns") == -1);
    assert(activity("drm-engine-render: 100 ns") == -1);
    assert(activity("drm-engine-render: 200 ns") == -1);
    const std::string cycles = "drm-client-id: 7\ndrm-cycles-gpu: ";
    assert(activity(cycles + "500\ndrm-total-cycles-gpu: 2000") == -1);
    assert(activity(cycles + "1200\ndrm-total-cycles-gpu: 3000") == 70);
    assert(activity(cycles + "100\ndrm-total-cycles-gpu: 4000") == -1);
    assert(activity(cycles + "200\ndrm-total-cycles-gpu: 4000") == -1);
    assert(activity("") == -1);
    assert(activity(cycles + "300\ndrm-total-cycles-gpu: 5000") == -1);
    fs::remove_all(root);
    std::cout << "Verified Android traffic, disk deltas and mobile GPU counters without host sysfs\n";
}
