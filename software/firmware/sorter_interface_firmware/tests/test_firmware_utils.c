#include "cobs.h"
#include "crc.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int failures;

#define CHECK(condition)                                                                                               \
    do {                                                                                                               \
        if (!(condition)) {                                                                                            \
            fprintf(stderr, "%s:%d: check failed: %s\n", __FILE__, __LINE__, #condition);                              \
            failures++;                                                                                                \
        }                                                                                                              \
    } while (0)

static void test_crc32(void) {
    static const char check_string[] = "123456789";
    static const uint8_t binary_data[] = {0x00, 0x01, 0x02, 0xFF};

    CHECK(crc32(check_string, sizeof(check_string) - 1) == UINT32_C(0xCBF43926));
    CHECK(crc32("", 0) == UINT32_C(0x00000000));
    CHECK(crc32(binary_data, sizeof(binary_data)) == UINT32_C(0x3FB23824));
}

static void test_cobs_encode_decode_without_zero_bytes(void) {
    const uint8_t input[] = {0x11, 0x22, 0x33};
    uint8_t encoded[sizeof(input) + 2];
    uint8_t decoded[sizeof(input)];

    CHECK(COBS_encode(input, sizeof(input), encoded, sizeof(encoded)) == (int)sizeof(encoded));
    CHECK(encoded[0] == sizeof(input) + 1);
    CHECK(memcmp(encoded + 1, input, sizeof(input)) == 0);
    CHECK(encoded[sizeof(encoded) - 1] == 0);

    CHECK(COBS_decode(encoded, sizeof(encoded) - 1, decoded, sizeof(decoded)) == (int)sizeof(input));
    CHECK(memcmp(decoded, input, sizeof(input)) == 0);
}

static void test_cobs_round_trip_with_zero_bytes(void) {
    const uint8_t input[] = {0x00, 0x11, 0x00, 0x22, 0x00, 0x00, 0x33};
    uint8_t encoded[sizeof(input) + 2];
    uint8_t decoded[sizeof(input)];

    int encoded_size = COBS_encode(input, sizeof(input), encoded, sizeof(encoded));
    CHECK(encoded_size > 0);
    if (encoded_size <= 0) {
        return;
    }

    CHECK(encoded[encoded_size - 1] == 0);
    for (int i = 0; i < encoded_size - 1; i++) {
        CHECK(encoded[i] != 0);
    }
    CHECK(COBS_decode(encoded, (uint8_t)(encoded_size - 1), decoded, sizeof(decoded)) == (int)sizeof(input));
    CHECK(memcmp(decoded, input, sizeof(input)) == 0);

    const uint8_t all_zeroes[] = {0x00, 0x00, 0x00};
    encoded_size = COBS_encode(all_zeroes, sizeof(all_zeroes), encoded, sizeof(encoded));
    CHECK(encoded_size > 0);
    if (encoded_size <= 0) {
        return;
    }
    CHECK(COBS_decode(encoded, (uint8_t)(encoded_size - 1), decoded, sizeof(decoded)) ==
          (int)sizeof(all_zeroes));
    CHECK(memcmp(decoded, all_zeroes, sizeof(all_zeroes)) == 0);
}

static void test_message_frame_round_trip(void) {
    uint8_t message[10] = {0x42, 0x10, 0x00, 0x02, 0x00, 0x7F};
    uint8_t encoded[sizeof(message) + 2];
    uint8_t decoded[sizeof(message)];

    uint32_t checksum = crc32(message, 6);
    memcpy(message + 6, &checksum, sizeof(checksum));
    const size_t message_size = sizeof(message);
    int encoded_size = COBS_encode(message, (uint8_t)message_size, encoded, sizeof(encoded));
    CHECK(encoded_size > 0);
    if (encoded_size <= 0) {
        return;
    }

    int decoded_size = COBS_decode(encoded, (uint8_t)(encoded_size - 1), decoded, sizeof(decoded));
    CHECK(decoded_size == (int)message_size);
    if (decoded_size != (int)message_size) {
        return;
    }

    uint32_t decoded_checksum;
    memcpy(&decoded_checksum, decoded + decoded_size - sizeof(decoded_checksum), sizeof(decoded_checksum));
    CHECK(crc32(decoded, (size_t)decoded_size - sizeof(decoded_checksum)) == decoded_checksum);
    CHECK(memcmp(decoded, message, message_size) == 0);
}

static void test_cobs_maximum_message_size(void) {
    uint8_t input[253];
    uint8_t encoded[255];
    uint8_t decoded[253];
    memset(input, 0x5A, sizeof(input));

    CHECK(COBS_encode(input, sizeof(input), encoded, sizeof(encoded)) == (int)sizeof(encoded));
    CHECK(encoded[0] == 254 && encoded[254] == 0);
    CHECK(COBS_decode(encoded, sizeof(encoded) - 1, decoded, sizeof(decoded)) == (int)sizeof(input));
    CHECK(memcmp(decoded, input, sizeof(input)) == 0);
}

static void test_cobs_errors(void) {
    uint8_t encoded[8];
    uint8_t decoded[8];
    const uint8_t input[] = {0x10, 0x20};
    const uint8_t encoded_block[] = {3, 0x10, 0x20};
    const uint8_t zero_in_encoded_data[] = {2, 0};
    const uint8_t truncated_block[] = {3, 0x10};
    const uint8_t zero_code[] = {0};

    CHECK(COBS_encode(input, sizeof(input), encoded, 3) == -1);
    CHECK(COBS_decode(encoded_block, sizeof(encoded_block), decoded, 1) == -1);
    CHECK(COBS_decode(encoded_block, 0, decoded, sizeof(decoded)) == -2);
    CHECK(COBS_decode(zero_code, sizeof(zero_code), decoded, sizeof(decoded)) == -2);
    CHECK(COBS_decode(zero_in_encoded_data, sizeof(zero_in_encoded_data), decoded, sizeof(decoded)) == -2);
    CHECK(COBS_decode(truncated_block, sizeof(truncated_block), decoded, sizeof(decoded)) == -2);
}

int main(void) {
    test_crc32();
    test_cobs_encode_decode_without_zero_bytes();
    test_cobs_round_trip_with_zero_bytes();
    test_message_frame_round_trip();
    test_cobs_maximum_message_size();
    test_cobs_errors();

    if (failures != 0) {
        fprintf(stderr, "%d firmware utility test(s) failed\n", failures);
        return 1;
    }

    puts("All firmware utility tests passed");
    return 0;
}
