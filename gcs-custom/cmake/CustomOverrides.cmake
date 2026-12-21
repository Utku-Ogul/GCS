# ============================================================================
# GCS - QGroundControl custom build overrides
# Included by QGC's root CMakeLists.txt at the start of the configure step.
# ============================================================================

# ---------------------------------------------------------------------------
# Version: our VERSION file + our git information instead of QGC's git tag
# (QGC's include(Git) finds version/Git.cmake before QGC's own module)
# ---------------------------------------------------------------------------
list(PREPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_LIST_DIR}/version")

# ---------------------------------------------------------------------------
# Branding / application identity  (change the names here)
# ---------------------------------------------------------------------------
set(QGC_APP_NAME        "GCS"                          CACHE STRING "App Name"         FORCE)
set(QGC_APP_DESCRIPTION "ArduPilot Ground Control Station" CACHE STRING "App description" FORCE)
set(QGC_ORG_NAME        "GCS"                          CACHE STRING "Organization name" FORCE)
set(QGC_ORG_DOMAIN      "gcs.local"                    CACHE STRING "Organization domain" FORCE)
set(QGC_PACKAGE_NAME    "org.gcs.groundstation"        CACHE STRING "Package identifier" FORCE)

# QGroundControl is a dual-licensed (Apache 2.0 / GPLv3) project; this build is distributed under the GPLv3.
string(TIMESTAMP _gcs_year "%Y")
set(QGC_APP_COPYRIGHT "Copyright (c) ${_gcs_year} GCS contributors. Modified version of QGroundControl, (c) its contributors. GPLv3."
    CACHE STRING "Copyright notice" FORCE)

# Our own icons: the QGroundControl name and logo are not used for this application
set(QGC_APPIMAGE_ICON_SCALABLE_PATH "${CMAKE_SOURCE_DIR}/${QGC_CUSTOM_DIR}/res/icons/gcs_logo.svg"
    CACHE FILEPATH "AppImage Icon SVG Path" FORCE)
set(QGC_APPIMAGE_ICON_256_PATH "${CMAKE_SOURCE_DIR}/${QGC_CUSTOM_DIR}/res/icons/gcs_logo_256.png"
    CACHE FILEPATH "AppImage 256x256 icon path" FORCE)

# ---------------------------------------------------------------------------
# Flight stack: ArduPilot only
# The PX4 firmware factory is turned off, the APM (ArduPilot) factory stays on.
# ---------------------------------------------------------------------------
set(QGC_DISABLE_PX4_PLUGIN_FACTORY ON  CACHE BOOL "Disable PX4 Plugin Factory" FORCE)
set(QGC_DISABLE_APM_PLUGIN_FACTORY OFF CACHE BOOL "Disable APM Plugin Factory" FORCE)
