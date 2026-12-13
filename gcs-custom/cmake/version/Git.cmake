# ----------------------------------------------------------------------------
# GCS sürüm bilgisi — QGC'nin cmake/modules/Git.cmake dosyasının yerine geçer.
#
# QGC kendi git etiketinden (ör. v5.1.5) sürüm üretir; biz uygulamanın BİZİM sürümümüzü
# göstermesini istiyoruz. CustomOverrides.cmake bu klasörü CMAKE_MODULE_PATH'in başına ekler,
# böylece QGC'nin include(Git) çağrısı bu dosyayı bulur. Üretilen değişkenler QGC'ninkilerle aynıdır.
#
#   sürüm         <- depo kökündeki VERSION dosyası (tek doğruluk kaynağı)
#   sürüm metni   <- git describe (ör. v0.1.0, v0.1.0-3-gabc1234, sonuna -dirty)
#   commit/dal    <- bizim deponun git bilgisi
# ----------------------------------------------------------------------------
include_guard(GLOBAL)

get_filename_component(_gcs_custom_dir "${CMAKE_CURRENT_LIST_DIR}/../.." REALPATH)   # sembolik bağın gerçek yeri
get_filename_component(GCS_REPO_DIR "${_gcs_custom_dir}/.." REALPATH)
set(_gcs_version_file "${GCS_REPO_DIR}/VERSION")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${_gcs_version_file}")   # VERSION değişince yeniden yapılandır

if(NOT EXISTS "${_gcs_version_file}")
    message(FATAL_ERROR "GCS: ${_gcs_version_file} bulunamadı")
endif()
file(STRINGS "${_gcs_version_file}" _gcs_version LIMIT_COUNT 1)
string(STRIP "${_gcs_version}" _gcs_version)
if(NOT _gcs_version MATCHES "^([0-9]+)\\.([0-9]+)\\.([0-9]+)$")
    message(FATAL_ERROR "GCS: VERSION dosyası MAJOR.MINOR.PATCH olmalı, bulunan: '${_gcs_version}'")
endif()
set(QGC_APP_VERSION       "${_gcs_version}")
set(QGC_APP_VERSION_MAJOR "${CMAKE_MATCH_1}")
set(QGC_APP_VERSION_MINOR "${CMAKE_MATCH_2}")
set(QGC_APP_VERSION_PATCH "${CMAKE_MATCH_3}")
set(QGC_APP_VERSION_STR   "v${_gcs_version}")
set(QGC_APP_VERSION_DEV   "0")
set(QGC_GIT_BRANCH "unknown")
set(QGC_GIT_HASH   "0000000")
set(QGC_GIT_DIRTY  FALSE)

find_package(Git QUIET)
if(GIT_FOUND AND EXISTS "${GCS_REPO_DIR}/.git")
    execute_process(COMMAND ${GIT_EXECUTABLE} describe --tags --match "v[0-9]*" --dirty --always
        WORKING_DIRECTORY "${GCS_REPO_DIR}" OUTPUT_VARIABLE _desc OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
    execute_process(COMMAND ${GIT_EXECUTABLE} rev-parse --short HEAD
        WORKING_DIRECTORY "${GCS_REPO_DIR}" OUTPUT_VARIABLE _hash OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
    execute_process(COMMAND ${GIT_EXECUTABLE} rev-parse --abbrev-ref HEAD
        WORKING_DIRECTORY "${GCS_REPO_DIR}" OUTPUT_VARIABLE _branch OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
    if(_hash)
        set(QGC_GIT_HASH "${_hash}")
    endif()
    if(_branch)
        set(QGC_GIT_BRANCH "${_branch}")
    endif()
    if(_desc MATCHES "-dirty$")
        set(QGC_GIT_DIRTY TRUE)
    endif()
    # Etiket VERSION ile uyumluysa git describe metnini kullan (etiketten sonraki commit sayısı + hash bilgisi)
    if(_desc MATCHES "^v${_gcs_version}(-|$)")
        set(QGC_APP_VERSION_STR "${_desc}")
        if(_desc MATCHES "^v[0-9.]+-([0-9]+)-g")
            set(QGC_APP_VERSION_DEV "${CMAKE_MATCH_1}")
        endif()
    elseif(_hash)
        # henüz etiketlenmemiş sürüm (VERSION yükseltildi, etiket gelecek)
        set(QGC_APP_VERSION_STR "v${_gcs_version}-dev+g${_hash}")
        if(QGC_GIT_DIRTY)
            string(APPEND QGC_APP_VERSION_STR "-dirty")
        endif()
    endif()
endif()

string(TIMESTAMP QGC_APP_DATE "%Y-%m-%dT%H:%M:%S%z" UTC)
if(GIT_FOUND AND EXISTS "${GCS_REPO_DIR}/.git")
    execute_process(COMMAND ${GIT_EXECUTABLE} log -1 --format=%aI
        WORKING_DIRECTORY "${GCS_REPO_DIR}" OUTPUT_VARIABLE _date OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
    if(_date)
        set(QGC_APP_DATE "${_date}")
    endif()
endif()

message(STATUS "GCS: sürüm ${QGC_APP_VERSION_STR} (${QGC_GIT_BRANCH}@${QGC_GIT_HASH})")

configure_file(
    "${CMAKE_SOURCE_DIR}/src/qgc_version.h.in"
    "${CMAKE_BINARY_DIR}/qgc_version.h"
    @ONLY
)
