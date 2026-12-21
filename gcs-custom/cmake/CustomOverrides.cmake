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

# Linux AppImage icon
if(EXISTS "${CMAKE_SOURCE_DIR}/${QGC_CUSTOM_DIR}/res/icons/custom_qgroundcontrol.svg")
    set(QGC_APPIMAGE_ICON_SCALABLE_PATH
        "${CMAKE_SOURCE_DIR}/${QGC_CUSTOM_DIR}/res/icons/custom_qgroundcontrol.svg"
        CACHE FILEPATH "AppImage Icon SVG Path" FORCE)
endif()

# ---------------------------------------------------------------------------
# Flight stack: ArduPilot only
# The PX4 firmware factory is turned off, the APM (ArduPilot) factory stays on.
# ---------------------------------------------------------------------------
set(QGC_DISABLE_PX4_PLUGIN_FACTORY ON  CACHE BOOL "Disable PX4 Plugin Factory" FORCE)
set(QGC_DISABLE_APM_PLUGIN_FACTORY OFF CACHE BOOL "Disable APM Plugin Factory" FORCE)
