// SPDX-License-Identifier: GPL-3.0-or-later
// Guest-only file dialogs on Luminux's private session bus. Applications in
// this guest already have the same filesystem access as the Files process.
// Return only the user's selection, to the requesting connection.
#pragma once
#include "base/dbus.h"
#include "base/json.h"
#include "base/strings.h"
#include <systemd/sd-bus.h>
#include <algorithm>
#include <cstdlib>
#include <tuple>

namespace fm::picker {
namespace bus = cutefish::base::dbus;
using Json = cutefish::base::json::Value;
using Rule = std::tuple<uint32_t, std::string>;
using Filter = std::tuple<std::string, std::vector<Rule>>;
using Pair = std::tuple<std::string, std::string>;
using Choice = std::tuple<std::string, std::string, std::vector<Pair>, std::string>;
constexpr auto desktop = "org.freedesktop.portal.Desktop";
constexpr auto root = "/org/freedesktop/portal/desktop";
constexpr auto request = "org.freedesktop.portal.Request";

inline std::string fileName(std::vector<uint8_t> bytes)
{
    if (!bytes.empty() && bytes.back() == 0)
        bytes.pop_back();
    if (std::find(bytes.begin(), bytes.end(), 0) != bytes.end())
        return {};
    return cutefish::base::strings::sanitizedUtf8(std::string(bytes.begin(), bytes.end()));
}

// Keep the original filter, including every pattern, for the response.
struct Request {
    std::unique_ptr<bus::Object> handle;
    std::vector<Filter> filters;
    bool closed = false;

    Json parameters(const std::string& mode, const std::string& parent,
                    const std::string& title, bus::VariantMap& options)
    {
        Json data = Json::object({{"mode",mode}, {"title",title}, {"parent_window",parent}});
        for (auto key : {"current_name","accept_label"})
            data.insert(key,options[key].value<std::string>());
        for (auto key : {"directory","multiple","modal"})
            data.insert(key,options[key].value<bool>(std::string_view(key)=="modal"));
        for (auto key : {"current_folder","current_file"})
            data.insert(key,fileName(options[key].value<std::vector<uint8_t>>()));
        Json::Array names;
        for (auto& bytes : options["files"].value<std::vector<std::vector<uint8_t>>>())
            names.emplace_back(fileName(bytes));
        data.insert("files",std::move(names));

        filters = options["filters"].value<std::vector<Filter>>();
        const auto selected = options["current_filter"].get<Filter>();
        if (selected && filters.empty())
            filters.push_back(*selected);
        Json::Array labels;
        for (const auto& filter : filters) {
            if (selected && filter == *selected)
                data.insert("filter_index",int(labels.size()));
            Json::Array rules;
            for (const auto& [type,value] : std::get<1>(filter))
                rules.push_back(Json::object({{"type",int(type)},{"value",value}}));
            labels.push_back(Json::object({{"name",std::get<0>(filter)},{"rules",std::move(rules)}}));
        }
        data.insert("filters",std::move(labels));
        Json::Array choices;
        for (const auto& [id,label,values,current] : options["choices"].value<std::vector<Choice>>()) {
            Json::Array items;
            for (const auto& [key,text] : values)
                items.push_back(Json::object({{"id",key},{"label",text}}));
            choices.push_back(Json::object({{"id",id},{"label",label},{"options",std::move(items)},{"selected",current}}));
        }
        data.insert("choices",std::move(choices));
        return data;
    }

    void respond(bus::Connection* connection, const std::string& caller,
                 const std::string& path, const Json& selection)
    {
        if (closed)
            return;
        auto reply = connection->newSignal(path,request,"Response");
        if (!reply.get() || sd_bus_message_set_destination(reply.get(),caller.c_str()) < 0)
            return;
        const uint32_t code = uint32_t(selection["response"].toInt(2));
        bus::VariantMap results;
        if (code == 0) {
            std::vector<std::string> uris;
            for (const auto& uri : selection["uris"].toArray())
                uris.push_back(uri.toString());
            results.emplace("uris",bus::Variant(uris));
            size_t index = size_t(selection["filter_index"].toInt());
            if (index < filters.size())
                results.emplace("current_filter",bus::Variant(filters[index]));
            std::vector<Pair> choices;
            for (const auto& [key,value] : selection["choices"].toObject())
                choices.emplace_back(key,value.toString());
            results.emplace("choices",bus::Variant(choices));
        }
        connection->send(reply.append(code,results));
    }
};
} // namespace fm::picker
