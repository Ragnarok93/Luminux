// SPDX-License-Identifier: GPL-3.0-or-later
#include "diskreader.h"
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

    const std::string prefix = proc + "/luminux-";
    const auto gpu = [&](const std::string& mem = "") {
        Metrics metrics;
        mobileGpu(metrics, "", mem, prefix);
        return metrics.gpus.at(0);
    };
    const auto missing = gpu();
    assert(!missing.hasBusy && !missing.hasFrequency && !missing.hasShared && !missing.hasTemperature);
    std::ofstream(prefix + "gpu-busy") << "37\n";
    std::ofstream(prefix + "gpu-khz") << "1095000\n";
    std::ofstream(prefix + "gpu-tmu") << "42.5  \n";
    const auto x = gpu("MemTotal: 8000000 kB\nGpuTotal: 1024 kB\n");
    assert(x.hasBusy && x.busy == 37 && x.hasFrequency && x.frequency == 1095);
    assert(x.hasTemperature && x.temperature == 42.005 && x.hasShared && x.sharedBytes == 1048576 && !x.hasVram);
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
    fs::create_symlink(prefix + "kgsl-hz", prefix + "link");
    assert(mkfifo((prefix + "fifo").c_str(), 0600) == 0);
    assert(readCounter(prefix + "link").empty() && readCounter(prefix + "fifo").empty());
    fs::remove_all(root);
    std::cout << "Verified Android traffic, disk deltas and mobile GPU counters without host sysfs\n";
}
