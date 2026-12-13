#pragma once

#include "QGCCorePlugin.h"
#include "QGCOptions.h"

Q_DECLARE_LOGGING_CATEGORY(GcsLog)

class GcsPlugin;

/// Uçuş ekranı seçenekleri (QGC varsayılanlarını burada ezebilirsiniz).
class GcsFlyViewOptions : public QGCFlyViewOptions
{
    Q_OBJECT

public:
    explicit GcsFlyViewOptions(QGCOptions *options, QObject *parent = nullptr);
};

/// Genel arayüz seçenekleri.
class GcsOptions : public QGCOptions
{
    Q_OBJECT

public:
    explicit GcsOptions(GcsPlugin *plugin, QObject *parent = nullptr);

    /// ArduPilot kullandığımız için PX4 log aktarım ayarlarını gizle.
    bool showPX4LogTransferOptions() const final { return false; }
    const QGCFlyViewOptions *flyViewOptions() const final { return _flyViewOptions; }

private:
    GcsFlyViewOptions *_flyViewOptions = nullptr;
};

/// GCS'nin ana eklentisi. QGroundControl'ün davranışını değiştirmek için
/// QGCCorePlugin'in sanal metodlarını burada override edin.
class GcsPlugin : public QGCCorePlugin
{
    Q_OBJECT

public:
    explicit GcsPlugin(QObject *parent = nullptr);

    static QGCCorePlugin *instance();

    QGCOptions *options() final { return _options; }

    /// Bağlantı yokken plan düzenleme varsayılanı: ArduPilot / Multirotor
    void adjustSettingMetaData(const QString &settingsGroup, FactMetaData &metaData, bool &userVisible) final;

    /// Araçtan gelen her MAVLink mesajı buradan geçer.
    /// Özel telemetri (ör. NAMED_VALUE_FLOAT, özel dialect) işlemek için kullanın.
    /// false dönerse mesaj QGC tarafından işlenmez.
    bool mavlinkMessage(Vehicle *vehicle, LinkInterface *link, const mavlink_message_t &message) final;

    QString stableDownloadLocation() const final { return QString(); }

private:
    GcsOptions *_options = nullptr;
};
