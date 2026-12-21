#pragma once

#include <QtQml/QQmlAbstractUrlInterceptor>

#include "QGCCorePlugin.h"
#include "QGCOptions.h"

Q_DECLARE_LOGGING_CATEGORY(GcsLog)

class GcsPlugin;

/// Replaces the QGroundControl logo resources with our own artwork (res/icons).
class GcsUrlInterceptor : public QQmlAbstractUrlInterceptor
{
public:
    QUrl intercept(const QUrl &url, DataType type) final;
};

/// Fly view options (override QGC defaults here).
class GcsFlyViewOptions : public QGCFlyViewOptions
{
    Q_OBJECT

public:
    explicit GcsFlyViewOptions(QGCOptions *options, QObject *parent = nullptr);
};

/// General user interface options.
class GcsOptions : public QGCOptions
{
    Q_OBJECT

public:
    explicit GcsOptions(GcsPlugin *plugin, QObject *parent = nullptr);

    /// We use ArduPilot, so hide the PX4 log transfer settings.
    bool showPX4LogTransferOptions() const final { return false; }
    const QGCFlyViewOptions *flyViewOptions() const final { return _flyViewOptions; }

private:
    GcsFlyViewOptions *_flyViewOptions = nullptr;
};

/// Main plugin of the GCS. To change QGroundControl's behaviour
/// override the virtual methods of QGCCorePlugin here.
class GcsPlugin : public QGCCorePlugin
{
    Q_OBJECT

public:
    explicit GcsPlugin(QObject *parent = nullptr);

    static QGCCorePlugin *instance();

    QGCOptions *options() final { return _options; }

    /// Default for plan editing without a connection: ArduPilot / Multirotor
    void adjustSettingMetaData(const QString &settingsGroup, FactMetaData &metaData, bool &userVisible) final;

    /// Every MAVLink message from the vehicle passes through here.
    /// Use it to handle custom telemetry (e.g. NAMED_VALUE_FLOAT, a custom dialect).
    /// If it returns false QGC does not process the message.
    bool mavlinkMessage(Vehicle *vehicle, LinkInterface *link, const mavlink_message_t &message) final;

    QQmlApplicationEngine *createQmlApplicationEngine(QObject *parent) final;
    void destroyQmlApplicationEngine(QQmlApplicationEngine *qmlEngine) final;

    QString stableDownloadLocation() const final { return QString(); }

private:
    GcsOptions *_options = nullptr;
    GcsUrlInterceptor _urlInterceptor;
};
