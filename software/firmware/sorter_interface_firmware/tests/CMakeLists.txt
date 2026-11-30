cmake_minimum_required(VERSION 3.13)

project(sorter_firmware_unit_tests C)

enable_testing()

add_executable(firmware_unit_tests
    test_firmware_utils.c
    ../cobs.c
    ../crc.c
)

target_include_directories(firmware_unit_tests PRIVATE ..)
target_compile_features(firmware_unit_tests PRIVATE c_std_11)

if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(firmware_unit_tests PRIVATE -Wall -Wextra)
endif()

add_test(NAME firmware_unit_tests COMMAND firmware_unit_tests)
