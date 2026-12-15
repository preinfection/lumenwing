# macrun: loading surface only; no asset catalog implementation.
project(CoreThemeDefinition)
set(DYLIB_COMPAT_VERSION "1.0.0")
set(DYLIB_CURRENT_VERSION "1.0.0")
set(FRAMEWORK_VERSION "A")
include_directories(${CMAKE_CURRENT_SOURCE_DIR}/include/CoreThemeDefinition)
remove_sdk_framework(CoreThemeDefinition)
generate_sdk_framework(CoreThemeDefinition
    VERSION ${FRAMEWORK_VERSION}
    HEADER "include/CoreThemeDefinition"
)
add_framework(CoreThemeDefinition
    FAT CURRENT_VERSION PRIVATE VERSION ${FRAMEWORK_VERSION}
    SOURCES CoreThemeDefinition.m
    DEPENDENCIES Foundation objc system
)
