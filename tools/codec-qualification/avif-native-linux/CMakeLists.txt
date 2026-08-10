cmake_minimum_required(VERSION 3.25)
project(bg_avif_vendor_probe LANGUAGES C)

if(NOT DEFINED BG_LIBAVIF_SOURCE OR
   NOT DEFINED BG_AOM_LIBRARY OR
   NOT DEFINED BG_AOM_INCLUDE_DIR OR
   NOT DEFINED BG_DAV1D_LIBRARY OR
   NOT DEFINED BG_DAV1D_INCLUDE_DIR)
  message(FATAL_ERROR "All BG_* source/library/include paths must be explicit")
endif()

foreach(path IN ITEMS
    "${BG_LIBAVIF_SOURCE}/CMakeLists.txt"
    "${BG_AOM_LIBRARY}"
    "${BG_AOM_INCLUDE_DIR}/aom/aom.h"
    "${BG_DAV1D_LIBRARY}"
    "${BG_DAV1D_INCLUDE_DIR}/dav1d/dav1d.h")
  if(NOT EXISTS "${path}")
    message(FATAL_ERROR "Pinned input does not exist: ${path}")
  endif()
endforeach()

# Only discover the platform thread abstraction. Third-party codec targets are
# declared from exact paths below, so libavif never invokes FindPkgConfig,
# Findaom.cmake, Finddav1d.cmake, or FetchContent for them.
set(THREADS_PREFER_PTHREAD_FLAG ON)
find_package(Threads REQUIRED)

add_library(aom STATIC IMPORTED GLOBAL)
set_target_properties(aom PROPERTIES
  IMPORTED_LOCATION "${BG_AOM_LIBRARY}"
  INTERFACE_INCLUDE_DIRECTORIES "${BG_AOM_INCLUDE_DIR}")
if(UNIX AND NOT APPLE)
  target_link_libraries(aom INTERFACE m)
endif()

add_library(dav1d::dav1d STATIC IMPORTED GLOBAL)
set_target_properties(dav1d::dav1d PROPERTIES
  IMPORTED_LOCATION "${BG_DAV1D_LIBRARY}"
  INTERFACE_INCLUDE_DIRECTORIES "${BG_DAV1D_INCLUDE_DIR}")
target_link_libraries(dav1d::dav1d INTERFACE Threads::Threads)
if(CMAKE_DL_LIBS)
  target_link_libraries(dav1d::dav1d INTERFACE "${CMAKE_DL_LIBS}")
endif()

set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
set(AVIF_CODEC_AOM SYSTEM CACHE STRING "" FORCE)
set(AVIF_CODEC_AOM_DECODE OFF CACHE BOOL "" FORCE)
set(AVIF_CODEC_AOM_ENCODE ON CACHE BOOL "" FORCE)
set(AVIF_CODEC_DAV1D SYSTEM CACHE STRING "" FORCE)
set(AVIF_CODEC_LIBGAV1 OFF CACHE STRING "" FORCE)
set(AVIF_CODEC_RAV1E OFF CACHE STRING "" FORCE)
set(AVIF_CODEC_SVT OFF CACHE STRING "" FORCE)
set(AVIF_CODEC_AVM OFF CACHE STRING "" FORCE)
set(AVIF_ZLIBPNG OFF CACHE STRING "" FORCE)
set(AVIF_JPEG OFF CACHE STRING "" FORCE)
set(AVIF_LIBYUV OFF CACHE STRING "" FORCE)
set(AVIF_LIBSHARPYUV OFF CACHE STRING "" FORCE)
set(AVIF_LIBXML2 OFF CACHE STRING "" FORCE)
set(AVIF_GTEST OFF CACHE STRING "" FORCE)
set(AVIF_FUZZTEST OFF CACHE STRING "" FORCE)
set(AVIF_BUILD_APPS OFF CACHE BOOL "" FORCE)
set(AVIF_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(AVIF_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(AVIF_BUILD_MAN_PAGES OFF CACHE BOOL "" FORCE)
set(AVIF_ENABLE_WERROR ON CACHE BOOL "" FORCE)
set(FETCHCONTENT_FULLY_DISCONNECTED ON CACHE BOOL "" FORCE)
set(FETCHCONTENT_UPDATES_DISCONNECTED ON CACHE BOOL "" FORCE)
set(CMAKE_DISABLE_FIND_PACKAGE_PkgConfig ON CACHE BOOL "" FORCE)

add_subdirectory("${BG_LIBAVIF_SOURCE}" libavif)

add_executable(codec_probe probe.c)
target_link_libraries(codec_probe PRIVATE avif aom dav1d::dav1d)
