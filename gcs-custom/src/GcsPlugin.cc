#include "GcsPlugin.h"

#include "AppSettings.h"
#include "FactMetaData.h"
#include "QGCLoggingCategory.h"
#include "QGCMAVLink.h"

#include <QtCore/QApplicationStatic>
#include <QtQml/QQmlApplicationEngine>

QGC_LOGGING_CATEGORY(GcsLog, "GCS.Plugin")

Q_APPLICATION_STATIC(GcsPlugin, _gcsPluginInstance);

/*===========================================================================*/

QUrl GcsUrlInterceptor::intercept(const QUrl &url, DataType type)
{
    Q_UNUSED(type);

    static const QHash<QString, QString> images = {
        { QStringLiteral("/res/QGCLogoFull.svg"),       QStringLiteral("qrc:/custom/img/gcs_logo.svg") },
        { QStringLiteral("/res/QGCLogoWhite.svg"),      QStringLiteral("qrc:/custom/img/gcs_logo_white.svg") },
        { QStringLiteral("/res/QGCLogoWhite"),          QStringLiteral("qrc:/custom/img/gcs_logo_white.svg") },
        { QStringLiteral("/res/QGCLogoArrow.svg"),      QStringLiteral("qrc:/custom/img/gcs_arrow.svg") },
        { QStringLiteral("/res/qgroundcontrol.ico"),    QStringLiteral("qrc:/custom/img/gcs_logo_256.png") },
    };
    if (url.scheme() == QStringLiteral("qrc")) {
        const auto it = images.constFind(url.path());
        if (it != images.constEnd()) {
            return QUrl(it.value());
        }
    }
    return url;
}

GcsFlyViewOptions::GcsFlyViewOptions(QGCOptions *options, QObject *parent)
    : QGCFlyViewOptions(options, parent)
{
}

GcsOptions::GcsOptions(GcsPlugin *plugin, QObject *parent)
    : QGCOptions(parent)
    , _flyViewOptions(new GcsFlyViewOptions(this, this))
{
    Q_UNUSED(plugin);
}

/*===========================================================================*/

GcsPlugin::GcsPlugin(QObject *parent)
    : QGCCorePlugin(parent)
    , _options(new GcsOptions(this, this))
{
    qCDebug(GcsLog) << "GCS plugin created" << this;
}

QGCCorePlugin *GcsPlugin::instance()
{
    return _gcsPluginInstance();
}

void GcsPlugin::adjustSettingMetaData(const QString &settingsGroup, FactMetaData &metaData, bool &userVisible)
{
    QGCCorePlugin::adjustSettingMetaData(settingsGroup, metaData, userVisible);

    if (settingsGroup == AppSettings::settingsGroup) {
        if (metaData.name() == AppSettings::offlineEditingFirmwareClassName) {
            metaData.setRawDefaultValue(QGCMAVLink::FirmwareClassArduPilot);
            userVisible = false;
        } else if (metaData.name() == AppSettings::offlineEditingVehicleClassName) {
            metaData.setRawDefaultValue(QGCMAVLink::VehicleClassMultiRotor);
        }
    }
}

QQmlApplicationEngine *GcsPlugin::createQmlApplicationEngine(QObject *parent)
{
    QQmlApplicationEngine *engine = QGCCorePlugin::createQmlApplicationEngine(parent);
    engine->addUrlInterceptor(&_urlInterceptor);
    return engine;
}

void GcsPlugin::destroyQmlApplicationEngine(QQmlApplicationEngine *qmlEngine)
{
    if (qmlEngine) {
        qmlEngine->removeUrlInterceptor(&_urlInterceptor);
    }
    QGCCorePlugin::destroyQmlApplicationEngine(qmlEngine);
}

bool GcsPlugin::mavlinkMessage(Vehicle *vehicle, LinkInterface *link, const mavlink_message_t &message)
{
    Q_UNUSED(vehicle);
    Q_UNUSED(link);

    switch (message.msgid) {
    // Example: catch custom messages here
    // case MAVLINK_MSG_ID_NAMED_VALUE_FLOAT: { ... break; }
    default:
        break;
    }

    return true; // let QGC keep processing the message normally
}
