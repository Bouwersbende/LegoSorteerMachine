cmake_minimum_required(VERSION 3.13)

project(sorter_firmware_unit_tests C CXX)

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

add_executable(message_processor_tests
    test_message_processor.cpp
    ../message.cpp
    ../cobs.c
    ../crc.c
)

target_include_directories(message_processor_tests PRIVATE ..)
target_compile_features(message_processor_tests PRIVATE cxx_std_11)

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(message_processor_tests PRIVATE -Wall -Wextra)
endif()

add_test(NAME message_processor_tests COMMAND message_processor_tests)
