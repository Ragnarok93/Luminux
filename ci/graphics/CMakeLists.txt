cmake_minimum_required(VERSION 3.22)
project(luminux_display LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
add_link_options("-Wl,-z,max-page-size=16384")
add_subdirectory(adrenotools)
add_library(luminux-display SHARED display.cpp waylandcomp/src/vk_loader.c)
target_link_libraries(luminux-display PRIVATE adrenotools android log dl)

# Keep the default presenter independent of imported Vulkan packages.
add_library(luminux-wayland SHARED wayland_output.cpp)
target_link_libraries(luminux-wayland PRIVATE android)
