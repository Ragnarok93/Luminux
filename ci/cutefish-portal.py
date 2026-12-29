#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offer the Files chooser on the private bus where no desktop portal runs."""
from pathlib import Path


def patch(file, marker, replacement):
    source = file.read_text()
    if source.count(marker) != 1:
        raise ValueError(f"Unexpected chooser source in {file} at {marker}")
    file.write_text(source.replace(marker, replacement))


header = Path("src/app/chooserservice.h")
client = header.with_suffix(".cpp")
patch(header, "    struct Dialog;", """    struct Dialog;
    std::unique_ptr<base::dbus::Object> m_portal;
    void chooseFile(base::dbus::MethodCall& call);""")
patch(client, '#include "base/json.h"', '#include "base/json.h"\n#include "luminux_portal.h"')
patch(client, "    base::Subscription finished;", """    base::Subscription finished;
    picker::Request portal;""")
patch(client, "    m_object.publish();", """    m_object.publish();
    if (std::getenv("LUMINUX_FILE_DIALOGS")) {
        using namespace base::dbus;
        m_portal = std::make_unique<Object>(bus,picker::root,"org.freedesktop.portal.FileChooser");
        for (const auto* method : {"OpenFile", "SaveFile", "SaveFiles"})
            m_portal->addMethod(method,"ssa{sv}","o",[this](MethodCall& call) { chooseFile(call); });
        m_portal->addProperty("version",[] { return uint32_t(4); });
        if (!m_portal->publish() || !bus->requestName(picker::desktop, Connection::DoNotQueue))
            m_portal.reset();
    }""")
patch(client, "void ChooserService::open(base::dbus::MethodCall& call)", """void ChooserService::chooseFile(base::dbus::MethodCall& call)
{
    using namespace base::dbus;
    std::string parent, title;
    VariantMap options;
    const auto caller = call.message().sender();
    if (!call.read(parent,title,options) || caller.empty() || caller.front() != ':' || m_dialogs.size() >= 32) {
        call.replyError("org.freedesktop.DBus.Error.Failed", "File chooser unavailable");
        return;
    }
    static uint64_t serial = 0;
    auto token = options["handle_token"].value<std::string>();
    if (token.empty())
        token = "dialog" + std::to_string(++serial);
    auto sender = caller.substr(1);
    std::replace(sender.begin(),sender.end(),'.','_');
    std::string id = std::string(picker::root) + "/request/" + sender + "/" + token;
    if (token.size() > 255 || token.find('/') != std::string::npos ||
        !sd_bus_object_path_is_valid(id.c_str()) || isOpen(caller,id)) {
        call.replyError("org.freedesktop.DBus.Error.InvalidArgs", "Invalid file chooser token");
        return;
    }

    auto dialog = std::make_unique<Dialog>();
    auto* d = dialog.get();
    d->id = id;
    d->caller = caller;
    auto data = d->portal.parameters(call.message().member(),parent,title,options);
    d->portal.handle = std::make_unique<Object>(m_bus,id,picker::request);
    d->portal.handle->addSignal("Response","ua{sv}");
    d->portal.handle->addMethod("Close","","",[this,d](MethodCall& close) {
        if (close.message().sender() != d->caller) {
            close.replyError("org.freedesktop.DBus.Error.AccessDenied","Not the requesting app");
            return;
        }
        close.reply();
        d->portal.closed = true;
        cancel(d);
    });
    if (!d->portal.handle->publish()) {
        call.replyError("org.freedesktop.DBus.Error.Failed", "Request unavailable");
        return;
    }
    d->chooser = std::make_unique<FileChooser>(std::move(data));
    d->finished = d->chooser->finished.connect([this,d](const base::json::Value& selection) {
        d->portal.respond(m_bus,d->caller,d->id,selection);
        finished(d,{});
    });
    d->window = std::make_unique<ChooserWindow>(*d->chooser);
    m_dialogs.push_back(std::move(dialog));
    watch(caller);
    call.reply(ObjectPath{id});
    d->window->show();
}

void ChooserService::open(base::dbus::MethodCall& call)""")
patch(client, "    dialog->call->reply(result);", """    if (dialog->call)
        dialog->call->reply(result);""")
with Path("CMakeLists.txt").open("a") as cmake:
    cmake.write("\ntarget_link_libraries(cutefish-filemanager PRIVATE systemd)\n")
