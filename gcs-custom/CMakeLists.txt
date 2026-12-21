# ============================================================================
# GCS - QGroundControl custom plugin (ArduPilot focused)
# This directory is symlinked into the QGC source tree as "custom/".
# ============================================================================

message(STATUS "GCS: ArduPilot adding custom plugin")

# ---------------------------------------------------------------------------
# Resource files (.qrc)
# ---------------------------------------------------------------------------
list(APPEND CUSTOM_RESOURCES ${CMAKE_CURRENT_SOURCE_DIR}/custom.qrc)
set(QGC_RESOURCES ${QGC_RESOURCES} ${CUSTOM_RESOURCES} CACHE STRING "Paths to .qrc Resources" FORCE)

set(QML_IMPORT_PATH ${QML_IMPORT_PATH} "${CMAKE_CURRENT_SOURCE_DIR}/res" CACHE STRING "Extra qml import paths" FORCE)

# ---------------------------------------------------------------------------
# C++ sources
# Add new files here.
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

# With these definitions QGCCorePlugin::instance() returns our class.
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
