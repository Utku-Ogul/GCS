# ============================================================================
# GCS - QGroundControl custom build overrides
# QGC kök CMakeLists.txt tarafından, configure aşamasının başında include edilir.
# ============================================================================

# ---------------------------------------------------------------------------
# Sürüm: QGC'nin git etiketi yerine bizim VERSION dosyamız + bizim git bilgimiz
# (version/Git.cmake, QGC'nin include(Git) çağrısında QGC'nin kendi modülünden önce bulunur)
# ---------------------------------------------------------------------------
list(PREPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_LIST_DIR}/version")

# ---------------------------------------------------------------------------
# Marka / uygulama kimliği  (isimleri burada değiştirin)
# ---------------------------------------------------------------------------
set(QGC_APP_NAME        "GCS"                          CACHE STRING "App Name"         FORCE)
set(QGC_APP_DESCRIPTION "ArduPilot Ground Control Station" CACHE STRING "App description" FORCE)
set(QGC_ORG_NAME        "GCS"                          CACHE STRING "Organization name" FORCE)
set(QGC_ORG_DOMAIN      "gcs.local"                    CACHE STRING "Organization domain" FORCE)
set(QGC_PACKAGE_NAME    "org.gcs.groundstation"        CACHE STRING "Package identifier" FORCE)

# Linux AppImage ikonu
if(EXISTS "${CMAKE_SOURCE_DIR}/${QGC_CUSTOM_DIR}/res/icons/custom_qgroundcontrol.svg")
    set(QGC_APPIMAGE_ICON_SCALABLE_PATH
        "${CMAKE_SOURCE_DIR}/${QGC_CUSTOM_DIR}/res/icons/custom_qgroundcontrol.svg"
        CACHE FILEPATH "AppImage Icon SVG Path" FORCE)
endif()

# ---------------------------------------------------------------------------
# Uçuş yığını: yalnızca ArduPilot
# PX4 firmware fabrikası kapatılır, APM (ArduPilot) fabrikası açık kalır.
# ---------------------------------------------------------------------------
set(QGC_DISABLE_PX4_PLUGIN_FACTORY ON  CACHE BOOL "Disable PX4 Plugin Factory" FORCE)
set(QGC_DISABLE_APM_PLUGIN_FACTORY OFF CACHE BOOL "Disable APM Plugin Factory" FORCE)
