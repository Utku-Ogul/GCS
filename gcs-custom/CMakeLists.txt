# ============================================================================
# GCS - QGroundControl custom plugin (ArduPilot odaklı)
# Bu dizin, QGC kaynak ağacında "custom/" olarak sembolik bağlanır.
# ============================================================================

message(STATUS "GCS: ArduPilot custom plugin ekleniyor")

# ---------------------------------------------------------------------------
# Kaynak dosyaları (.qrc)
# ---------------------------------------------------------------------------
list(APPEND CUSTOM_RESOURCES ${CMAKE_CURRENT_SOURCE_DIR}/custom.qrc)
set(QGC_RESOURCES ${QGC_RESOURCES} ${CUSTOM_RESOURCES} CACHE STRING "Paths to .qrc Resources" FORCE)

set(QML_IMPORT_PATH ${QML_IMPORT_PATH} "${CMAKE_CURRENT_SOURCE_DIR}/res" CACHE STRING "Extra qml import paths" FORCE)

# ---------------------------------------------------------------------------
# C++ kaynakları
# Yeni dosya eklerken buraya ekleyin.
# ---------------------------------------------------------------------------
set(CUSTOM_SOURCES
    ${CMAKE_CURRENT_SOURCE_DIR}/src/GcsPlugin.cc
    ${CMAKE_CURRENT_SOURCE_DIR}/src/GcsPlugin.h
    CACHE INTERNAL "" FORCE
)

set(CUSTOM_LIBRARIES
    CACHE INTERNAL "" FORCE
)

set(CUSTOM_INCLUDE_DIRECTORIES
    ${CMAKE_CURRENT_SOURCE_DIR}/src
    CACHE INTERNAL "" FORCE
)

# QGCCorePlugin::instance() bu tanımlarla bizim sınıfımızı döndürür.
set(CUSTOM_DEFINITIONS
    QGC_CUSTOM_BUILD
    CUSTOMHEADER="GcsPlugin.h"
    CUSTOMCLASS=GcsPlugin
    CACHE INTERNAL "" FORCE
)

set(CUSTOM_QT_COMPONENTS
    Core
    CACHE INTERNAL "" FORCE
)
