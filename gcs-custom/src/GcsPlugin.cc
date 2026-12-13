#include "GcsPlugin.h"

#include "AppSettings.h"
#include "FactMetaData.h"
#include "QGCLoggingCategory.h"
#include "QGCMAVLink.h"

#include <QtCore/QApplicationStatic>

QGC_LOGGING_CATEGORY(GcsLog, "GCS.Plugin")

Q_APPLICATION_STATIC(GcsPlugin, _gcsPluginInstance);

/*===========================================================================*/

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
    qCDebug(GcsLog) << "GCS plugin olusturuldu" << this;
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

bool GcsPlugin::mavlinkMessage(Vehicle *vehicle, LinkInterface *link, const mavlink_message_t &message)
{
    Q_UNUSED(vehicle);
    Q_UNUSED(link);

    switch (message.msgid) {
    // Örnek: özel mesajları burada yakalayın
    // case MAVLINK_MSG_ID_NAMED_VALUE_FLOAT: { ... break; }
    default:
        break;
    }

    return true; // QGC mesajı normal şekilde işlemeye devam etsin
}
