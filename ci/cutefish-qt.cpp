// SPDX-License-Identifier: GPL-3.0-or-later
// Qt registers real DBusMenu actions but on Wayland the registration ID is
// a process-local QWindow counter. Ask Cutefish for *our own* export and
// publish it on the associated wl_surface through KDE's appmenu protocol.
#include <QCryptographicHash>
#include <QDBusConnection>
#include <QDBusContext>
#include <QDBusMessage>
#include <QDBusPendingReply>
#include <QDBusServiceWatcher>
#include <QFileInfo>
#include <QGenericPlugin>
#include <QGuiApplication>
#include <QMenuBar>
#include <QPointer>
#include <QSaveFile>
#include <QSettings>
#include <QTimer>
#include <QWindow>
#include <qpa/qplatformmenu.h>
#include <qpa/qplatformnativeinterface.h>
#include <wayland-client.h>
#include "appmenu.h"

namespace {
const QString registrar = QStringLiteral("com.canonical.AppMenu.Registrar");
const QString control = QStringLiteral("/org/luminux/QtMenu");

QString identityIfEnabled()
{
    if (qEnvironmentVariableIsSet("LUMINUX_MENU_DISABLE"))
        return {};
    QSettings policy(qEnvironmentVariable("XDG_RUNTIME_DIR") + "/luminux-menus/policy", QSettings::IniFormat);
    if (!policy.value("menus/automatic", false).toBool())
        return {};
    const QFileInfo binary(QCoreApplication::applicationFilePath());
    QString name = binary.fileName();
    if (name == "app" && binary.absolutePath().contains("/luminux-store/"))
        name = QFileInfo(binary.absolutePath()).fileName();
    auto digest = [](const QString &key) {
        return QString::fromLatin1(QCryptographicHash::hash(key.toUtf8(), QCryptographicHash::Sha256).toHex());
    };
    const auto id = digest(name);
    if (policy.contains("disabled/" + id) || policy.contains("disabled/" + digest(QCoreApplication::applicationName())))
        return {};
    return id;
}

struct Binding : QObject {
    QPointer<QMenuBar> bar;
    QPointer<QWindow> window;
    QString path, importer, eventPath;
    org_kde_kwin_appmenu *menu = nullptr;
    bool confirmed = false;
    void report(const QByteArray &state) const
    {
        if (qEnvironmentVariableIsSet("WAYLAND_DEBUG"))
            qInfo("luminux %s %s", state.constData(), qPrintable(path));
        QSaveFile event(eventPath);
        if (event.open(QIODevice::WriteOnly) && event.write(state) == state.size())
            event.commit();
    }
    ~Binding() override
    {
        if (menu)
            org_kde_kwin_appmenu_release(menu);
    }
};

class Bridge final : public QObject, protected QDBusContext {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.luminux.QtMenu1")
    QDBusConnection bus = QDBusConnection::sessionBus();
    QDBusServiceWatcher watcher{registrar, bus, QDBusServiceWatcher::WatchForUnregistration, this};
    wl_display *display;
    wl_registry *registry = nullptr;
    org_kde_kwin_appmenu_manager *manager = nullptr;
    const QString eventPrefix;
    QHash<QObject *, Binding *> bindings;
    QSet<QObject *> pending;

    void restore(Binding *binding, const char *reason)
    {
        QPointer<QMenuBar> bar = binding->bar;
        if (bar) {
            bindings.remove(bar);
            if (bar->isNativeMenuBar())
                binding->report(reason);
        }
        delete binding;
        // Qt hides its QMenuBar when the registrar exists, before it knows
        // if the compositor can associate its counter with a real surface.
        if (bar && bar->isNativeMenuBar())
            bar->setNativeMenuBar(false);
    }

    void publish(Binding *b)
    {
        if (!manager || !b->window || !b->bar || b->menu || b->path.isEmpty() ||
            b->bar->window()->windowHandle() != b->window || !b->window->isVisible())
            return;
        auto *surface = static_cast<wl_surface *>(
                QGuiApplication::platformNativeInterface()->nativeResourceForWindow("surface", b->window));
        if (!surface)
            return;
        b->menu = org_kde_kwin_appmenu_manager_create(manager, surface);
        if (b->menu) {
            org_kde_kwin_appmenu_set_address(b->menu, bus.baseService().toLatin1(), b->path.toLatin1());
            // This request originates in a D-Bus callback. An idle Qt
            // Wayland window may have finished submitting its last frame.
            wl_display_flush(display);
        }
    }

    void requestAddress(Binding *binding)
    {
        auto msg = QDBusMessage::createMethodCall(binding->importer, "/com/canonical/AppMenu/Registrar",
                                                   registrar, "GetOwnMenu");
        msg << quint32(binding->window->winId());
        auto *reply = new QDBusPendingCallWatcher(bus.asyncCall(msg, 2000), binding);
        connect(reply, &QDBusPendingCallWatcher::finished, binding, [this, binding, reply] {
            QDBusPendingReply<QDBusObjectPath> result = *reply;
            reply->deleteLater();
            if (!result.isValid())
                return;
            const auto path = result.value().path();
            if (!path.startsWith("/MenuBar/") || !bus.objectRegisteredAt(path))
                return;
            binding->path = path;
            if (qEnvironmentVariableIsSet("WAYLAND_DEBUG"))
                qInfo("luminux QtMenu1 publish %s %s", qPrintable(path), qPrintable(binding->importer));
            publish(binding);
        });
    }

    void observe(QMenuBar *bar)
    {
        if (pending.contains(bar))
            return;
        pending.insert(bar);
        connect(bar, &QObject::destroyed, this, &Bridge::removed, Qt::UniqueConnection);
        QTimer::singleShot(0, this, [this, bar] {
            if (!pending.remove(bar))
                return;
            delete bindings.take(bar);
            QWindow *window = bar->window()->windowHandle();
            // Other themes can have a fully native menu platform. Only
            // adapt the Qt Unix DBusMenu exporter with local window IDs.
            auto *platform = bar->platformMenuBar();
            if (!platform || !platform->inherits("QDBusMenuBar") || !window || !window->isVisible())
                return;
            if (window->transientParent() || window->type() != Qt::Window) {
                bar->setNativeMenuBar(false);
                return;
            }
            auto *binding = new Binding;
            bindings.insert(bar, binding);
            binding->bar = bar;
            binding->window = window;
            // An application can switch to a local bar without destroying
            // its QMenuBar or closing the D-Bus session.
            connect(platform, &QObject::destroyed, binding, [this, bar] { removed(bar); });
            binding->eventPath = eventPrefix + QString::number(window->winId()) + ".event";
            // Qt 6 may omit the sender from a pending call's reply.
            // Resolve it explicitly before asking for our own export.
            // Both GetOwnMenu and the acknowledgement must use this owner.
            auto msg = QDBusMessage::createMethodCall("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                                       "org.freedesktop.DBus", "GetNameOwner");
            msg << registrar;
            auto *reply = new QDBusPendingCallWatcher(bus.asyncCall(msg, 2000), binding);
            connect(reply, &QDBusPendingCallWatcher::finished, binding, [this, binding, reply] {
                QDBusPendingReply<QString> result = *reply;
                reply->deleteLater();
                if (!result.isValid() || !result.value().startsWith(':') || !binding->window)
                    return;
                binding->importer = result.value();
                requestAddress(binding);
            });
            QTimer::singleShot(5000, binding, [this, binding] {
                if (!binding->confirmed) {
                    if (qEnvironmentVariableIsSet("WAYLAND_DEBUG"))
                        qInfo("luminux QtMenu1 timeout registered=%d", int(!binding->path.isEmpty()
                              && bus.objectRegisteredAt(binding->path)));
                    restore(binding, "qt-timeout");
                }
            });
        });
    }

    void removed(QObject *object)
    {
        pending.remove(object);
        delete bindings.take(object);
    }

    bool eventFilter(QObject *object, QEvent *event) override
    {
        const auto type = event->type();
        if (type == QEvent::Show || type == QEvent::ShowToParent || type == QEvent::ParentChange) {
            if (auto *bar = qobject_cast<QMenuBar *>(object)) {
                observe(bar);
            } else if (auto *top = qobject_cast<QWidget *>(object); top && top->isWindow() && type != QEvent::ParentChange) {
                for (auto *child : top->findChildren<QMenuBar *>())
                    if (child->window() == top && child->isNativeMenuBar())
                        observe(child);
            }
        }
        return false;
    }

    static void announced(void *data, wl_registry *reg, uint32_t id, const char *name, uint32_t version)
    {
        auto *self = static_cast<Bridge *>(data);
        if (version < 2 || qstrcmp(name, org_kde_kwin_appmenu_manager_interface.name) || self->manager)
            return;
        self->manager = static_cast<org_kde_kwin_appmenu_manager *>(
            wl_registry_bind(reg, id, &org_kde_kwin_appmenu_manager_interface, 2));
        for (Binding *b : self->bindings)
            self->publish(b);
    }

    Binding *matching(const QDBusObjectPath &path)
    {
        if (qEnvironmentVariableIsSet("WAYLAND_DEBUG") && calledFromDBus())
            qInfo("luminux QtMenu1 %s %s", qPrintable(path.path()), qPrintable(message().service()));
        if (calledFromDBus())
            for (Binding *b : bindings)
                if (b->menu && b->path == path.path() && b->importer == message().service())
                    return b;
        return nullptr;
    }

public slots:
    void Imported(const QDBusObjectPath &path)
    {
        if (auto *b = matching(path); b && !b->confirmed) {
            b->confirmed = true;
            b->report("qt-imported");
        }
    }
    void Withdrawn(const QDBusObjectPath &path)
    {
        if (auto *b = matching(path))
            QTimer::singleShot(0, b, [this, b] { restore(b, "qt-withdrawn"); });
    }

public:
    Bridge(wl_display *display, const QString &identity)
        : display(display)
        , eventPrefix(qEnvironmentVariable("XDG_RUNTIME_DIR") + "/luminux-menus/" + identity + "-"
                      + QString::number(QCoreApplication::applicationPid()) + "-")
    {
        static const wl_registry_listener listener = {announced, [](void *, wl_registry *, uint32_t) {}};
        registry = wl_display_get_registry(display);
        wl_registry_add_listener(registry, &listener, this);
        if (!bus.registerObject(control, this, QDBusConnection::ExportAllSlots)
            && qEnvironmentVariableIsSet("WAYLAND_DEBUG"))
            qWarning("luminux QtMenu1 control registration failed");
        connect(&watcher, &QDBusServiceWatcher::serviceUnregistered, this, [this] {
            for (auto *binding : bindings.values())
                restore(binding, "qt-withdrawn");
        });
        qGuiApp->installEventFilter(this);
    }
    ~Bridge() override
    {
        bus.unregisterObject(control);
        qDeleteAll(bindings);
        if (manager)
            org_kde_kwin_appmenu_manager_release(manager);
        wl_registry_destroy(registry);
    }
};
} // namespace

class LuminuxPlugin final : public QGenericPlugin {
    Q_OBJECT
    Q_PLUGIN_METADATA(IID QGenericPluginFactoryInterface_iid FILE "luminux.json")
public:
    QObject *create(const QString &, const QString &) override
    {
        if (qgetenv("WAYLAND_DISPLAY") != "cutefish-0" || qgetenv("XDG_CURRENT_DESKTOP") != "Cutefish" ||
            !QGuiApplication::platformName().startsWith("wayland"))
            return new QObject;
        // Qt's loader checks the major version. Private QPA use also
        // requires the exact Qt build version used by the Debian headers.
        const auto identity = identityIfEnabled();
        if (!qstrcmp(qVersion(), QT_VERSION_STR) && !identity.isEmpty()) {
            auto *native = QGuiApplication::platformNativeInterface();
            if (auto *display = native ? native->nativeResourceForIntegration("display") : nullptr)
                return new Bridge(static_cast<wl_display *>(display), identity);
        }
        QCoreApplication::setAttribute(Qt::AA_DontUseNativeMenuBar);
        return new QObject;
    }
};

#include "cutefish-qt.moc"
