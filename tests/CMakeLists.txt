# Unit tests: each one compiles only the sources it needs, not the whole program
find_package(Qt5 COMPONENTS Concurrent Core Gui Widgets Test REQUIRED)

# Visual C++ has M_PI only with this, and "\u2212" only if the text is kept as UTF-8
add_compile_definitions(_USE_MATH_DEFINES)
if(MSVC)
    add_compile_options(/utf-8)
endif()

function(candle_unit_test name)
    add_executable(${name} unit/${name}.cpp ${ARGN})
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/src/candle)
    target_link_libraries(${name} PRIVATE Qt5::Core Qt5::Test)
    add_test(NAME ${name} COMMAND ${name})
    set_tests_properties(${name} PROPERTIES TIMEOUT 120)
endfunction()

file(GLOB PARSER_SOURCES ${CMAKE_SOURCE_DIR}/src/candle/parser/*.cpp)

candle_unit_test(tst_portable ${CMAKE_SOURCE_DIR}/src/candle/utils/portable.cpp)
candle_unit_test(tst_programsource ${CMAKE_SOURCE_DIR}/src/candle/tables/programsource.cpp)
candle_unit_test(tst_holdsequence
    ${CMAKE_SOURCE_DIR}/src/candle/shopview/holdsequence.cpp
    ${CMAKE_SOURCE_DIR}/src/candle/shopview/alarmtext.cpp)
candle_unit_test(tst_machinelimits
    ${CMAKE_SOURCE_DIR}/src/candle/shopview/machinelimits.cpp
    ${CMAKE_SOURCE_DIR}/src/candle/logging/loggingcategories.cpp
    ${PARSER_SOURCES})
target_link_libraries(tst_machinelimits PRIVATE Qt5::Widgets Qt5::Concurrent)
target_compile_definitions(tst_machinelimits PRIVATE REFUSED="${CMAKE_CURRENT_SOURCE_DIR}/unit/refused.py")

candle_unit_test(tst_framepacer)

candle_unit_test(tst_shopbuttons
    ${CMAKE_SOURCE_DIR}/src/candle/shopview/shopbuttons.cpp
    ${CMAKE_SOURCE_DIR}/src/candle/shopview/shopbuttons.h)
target_link_libraries(tst_shopbuttons PRIVATE Qt5::Widgets)
# Without a display. On Windows vcpkg copies only the "windows" plugin beside the test, and a
# missing plugin opens an error box that waits for a click for ever.
if(NOT WIN32)
    set_tests_properties(tst_shopbuttons PROPERTIES ENVIRONMENT QT_QPA_PLATFORM=offscreen)
endif()
