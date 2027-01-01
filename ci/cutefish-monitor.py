# SPDX-License-Identifier: GPL-3.0-or-later
"""Adapt the pinned native Cutefish System Monitor at build time."""
from pathlib import Path


def change(file, before, after):
    path = Path("src") / file
    text = path.read_text()
    if text.count(before) != 1:
        raise SystemExit(f"Unexpected {path} near {before!r}")
    path.write_text(text.replace(before, after))


def insert(file, anchor, extra):
    change(file, anchor, anchor + "\n" + extra)


insert("metrics.h", "struct Metrics\n{", """    std::string networkSource, diskSource;
    bool networkReady = true;
    bool networkRate() const { return networkReady && !networkSource.empty(); }""")
insert("metrics.h", "struct Gpu\n{", """    bool hasShared = false;
    uint64_t sharedBytes = 0;""")
for file in ["procreader.h", "networkreader.cpp", "diskreader.cpp"]:
    anchor = '#include "metrics.h"' if file.endswith(".h") else '#include "fileutil.h"'
    insert(file, anchor, '#include "luminux_monitor.h"')
insert("procreader.h", "    NetworkReader m_networks;", "    luminux::Sample m_android;")

# Send a payload-free request early so Android and Linux can sample in parallel.
insert("procreader.cpp", "    Snapshot snapshot;", """    const uint64_t requested = luminux::bootMs();
    const bool sent = luminux_android::requestMarker("/tmp/luminux-monitor.request");""")
# A process-only procfs may omit all global counters. Keep the readable
# processes and other independent resources available in that case.
change("procreader.cpp", '''    if (!stat.starts_with("cpu ") || memory.empty()) {
        snapshot.error = tr("System information is unavailable.");
        return snapshot;
    }''', '''    if (!stat.starts_with("cpu ") || memory.empty())
        snapshot.error = tr("Some system counters are unavailable.");''')
insert("procreader.cpp", "    m_gpus.sample(&metrics, snapshot.processes, elapsed);", """    const auto host = luminux::hostSample(sent ? requested : 0);
    luminux::network(metrics, host, m_android);
    luminux::diskScope(metrics, snapshot.processes);
    luminux::mobileGpu(metrics, host.model, memory);""")

change("networkreader.cpp", 'const bool physical = fileExists(directory + "/device");',
       'const bool physical = luminux::networkLink(name) || fileExists(directory + "/device");')
change("networkreader.cpp", """        const uint64_t rx = toUnsigned(values[0]);
        const uint64_t tx = toUnsigned(values[8]);""", """        uint64_t rx, tx;
        if (!parseNumber(values[0], &rx) || !parseNumber(values[8], &tx))
            continue;""")
change("diskreader.cpp", '''        if (!fileExists(path + "/device"))
            continue;
        const uint64_t readBytes = toUnsigned(values[5]) * 512;
        const uint64_t writeBytes = toUnsigned(values[9]) * 512;''',
       '''        if (!luminux::wholeDisk(name) && !fileExists(path + "/device"))
            continue;
        uint64_t reads, writes;
        if (!parseNumber(values[5], &reads) || !parseNumber(values[9], &writes)
            || reads > UINT64_MAX / 512 || writes > UINT64_MAX / 512)
            continue;
        const uint64_t readBytes = reads * 512;
        const uint64_t writeBytes = writes * 512;''')

window = "views/mainwindow.cpp"
page = "views/resourcepage.cpp"
# Let small but real transfers register on the sidebar graphs.
for card in ("disk", "network"):
    change(window, f"{card}->setScaleFloor(1024 * 1024);", f"{card}->setScaleFloor(1024);")
change(window, '''    set(m_root->network, "↓ " + Monitor::formatRate(metrics.download), "↑ " + Monitor::formatRate(metrics.upload),
        sumSeries(history.download, history.upload));''',
       '''    if (metrics.networkRate())
        set(m_root->network, "↓ " + Monitor::formatRate(metrics.download), "↑ " + Monitor::formatRate(metrics.upload),
            sumSeries(history.download, history.upload));
    else
        set(m_root->network, "—", metrics.networkSource.empty() ? tr("Unavailable") : tr("Collecting data…"), {});''')
change(window, '''    set(m_root->disk, Monitor::formatRate(metrics.diskRead), format(tr("Write {rate}"), {{"rate", Monitor::formatRate(metrics.diskWrite)}}),
        sumSeries(history.diskRead, history.diskWrite));''',
       '''    if (!metrics.diskSource.empty())
        set(m_root->disk, Monitor::formatRate(metrics.diskRead), format(tr("Write {rate}"), {{"rate", Monitor::formatRate(metrics.diskWrite)}}),
            sumSeries(history.diskRead, history.diskWrite));
    else
        set(m_root->disk, "—", tr("Unavailable"), {});''')
change(window, '        if (index < history.gpus.size())',
       '        if ((gpu.hasBusy || gpu.hasTemperature) && index < history.gpus.size())')
change(window, '''        set(m_root->gpus[index], gpu.hasBusy ? Monitor::formatPercent(gpu.busy) : gpu.active ? temperature : "—",
            std::move(subtitle), std::move(values));''',
       '''        const auto value = gpu.hasBusy ? Monitor::formatPercent(gpu.busy)
            : !gpu.active ? std::string("—")
            : gpu.hasTemperature && gpu.temperature >= 0 ? temperature
            : gpu.hasFrequency ? std::to_string(std::lround(gpu.frequency)) + " MHz"
            : gpu.hasShared ? Monitor::formatBytes(double(gpu.sharedBytes)) : "—";
        set(m_root->gpus[index], value, std::move(subtitle), std::move(values));''')
insert(window, "#include <algorithm>", "#include <cmath>")

change(page, '        addHeading(tr("Network interfaces"));',
       '        if (!metrics.interfaces.empty()) addHeading(tr("Network interfaces"));')
for metric in ("download", "upload"):
    anchor = f"Monitor::formatRate(metrics.{metric})"
    change(page, f"setValue({anchor});", f'setValue(metrics.networkRate() ? {anchor} : "—");')
for metric in ("received", "sent"):
    anchor = f"Monitor::formatBytes(double(metrics.{metric}))"
    change(page, f"setValue({anchor});", f'setValue(metrics.networkSource.empty() ? "—" : {anchor});')
change(page, '''        value = Monitor::formatRate(metrics.download);
        subtitle = tr("Physical network interfaces");''', '''        value = metrics.networkRate() ? Monitor::formatRate(metrics.download) : "—";
        subtitle = metrics.networkSource.empty() ? tr("Unavailable") : metrics.networkSource;
        if (!metrics.networkRate()) break;''')
change(page, '''        value = Monitor::formatRate(metrics.diskRead);
        subtitle = tr("Physical disks");''', '''        value = metrics.diskSource.empty() ? "—" : Monitor::formatRate(metrics.diskRead);
        subtitle = metrics.diskSource.empty() ? tr("Unavailable") : metrics.diskSource;
        if (metrics.diskSource.empty()) break;''')
change(page, "setValue(Monitor::formatBytes(double(disk.size)))",
       'setValue(disk.size ? Monitor::formatBytes(double(disk.size)) : "—")')
change(page, 'trNoop("Power")};', 'trNoop("Power"), trNoop("Shared GPU memory")};')
insert(page, '            section.rows[9]->setVisible(gpu->hasPower);',
       '''            section.rows[10]->setValue(Monitor::formatBytes(double(gpu->sharedBytes)));
            section.rows[10]->setVisible(gpu->hasShared);''')
change(page, '''section.rows[1]->setValue(gpu->active ? tr("Active") : tr("Powered off"));''',
       '''section.rows[1]->setValue(gpu->id == "android"
                ? (gpu->hasBusy || gpu->hasTemperature || gpu->hasFrequency || gpu->hasShared
                    ? tr("Device-wide") : tr("Counters unavailable"))
                : (gpu->active ? tr("Active") : tr("Powered off")));''')
change(page, "    const bool temperature = gpu && !gpu->hasBusy;",
       """    const bool temperature = gpu && !gpu->hasBusy && gpu->hasTemperature;
    m_chart->setVisible(!gpu || gpu->hasBusy || temperature);""")
