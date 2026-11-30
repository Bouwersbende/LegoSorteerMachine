#include "message.h"
#include "crc.h"

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

static int failures;
static int handler_calls;
static std::vector<uint8_t> transmitted;

#define CHECK(condition)                                                                                               \
    do {                                                                                                               \
        if (!(condition)) {                                                                                            \
            std::fprintf(stderr, "%s:%d: check failed: %s\n", __FILE__, __LINE__, #condition);                        \
            failures++;                                                                                                \
        }                                                                                                              \
    } while (0)

static bool valid_channel(uint8_t channel) { return channel < 2; }

static void echo_handler(const BusMessage *msg, BusMessage *resp) {
    handler_calls++;
    resp->channel = msg->channel;
    resp->payload_length = 1;
    resp->payload[0] = static_cast<uint8_t>(msg->payload[0] + 1);
}

static void channel_handler(const BusMessage *msg, BusMessage *resp) {
    handler_calls++;
    resp->channel = msg->channel;
    resp->payload_length = 0;
}

static const CommandTable test_command_table = [] {
    CommandTable table{};
    table.prefix = "TEST";
    table.commands[0] = {"ECHO", "", "B", 1, nullptr, echo_handler};
    table.commands[1] = {"CHANNEL", "", "", 0, valid_channel, channel_handler};
    return table;
}();

static MasterCommandTable test_command_tables = {&test_command_table};

static void capture_transmission(const char *data, int length) {
    transmitted.assign(data, data + length);
}

static void reset_test_state() {
    handler_calls = 0;
    transmitted.clear();
}

static std::vector<uint8_t> encode_request(uint8_t address, uint8_t command, uint8_t channel,
                                          const std::vector<uint8_t> &payload, bool corrupt_crc = false,
                                          uint8_t declared_payload_length = 0xFF) {
    const uint8_t payload_length = declared_payload_length == 0xFF
                                       ? static_cast<uint8_t>(payload.size())
                                       : declared_payload_length;
    std::vector<uint8_t> message(4 + payload.size() + sizeof(uint32_t));
    message[0] = address;
    message[1] = command;
    message[2] = channel;
    message[3] = payload_length;
    if (!payload.empty()) {
        std::memcpy(message.data() + 4, payload.data(), payload.size());
    }

    uint32_t checksum = crc32(message.data(), message.size() - sizeof(checksum));
    if (corrupt_crc) {
        checksum ^= 1;
    }
    std::memcpy(message.data() + message.size() - sizeof(checksum), &checksum, sizeof(checksum));

    std::vector<uint8_t> encoded(message.size() + 2);
    const int encoded_size = COBS_encode(message.data(), static_cast<uint8_t>(message.size()), encoded.data(),
                                         static_cast<uint8_t>(encoded.size()));
    CHECK(encoded_size > 0);
    if (encoded_size <= 0) {
        return {};
    }
    encoded.resize(static_cast<size_t>(encoded_size));
    return encoded;
}

static void submit_encoded(BusMessageProcessor &processor, const std::vector<uint8_t> &encoded) {
    for (uint8_t byte : encoded) {
        processor.processIncomingData(static_cast<char>(byte));
    }
    processor.processQueuedMessage();
}

static std::vector<uint8_t> decode_transmission() {
    if (transmitted.empty()) {
        CHECK(false);
        return {};
    }

    std::vector<uint8_t> decoded(COBS_MAX_MESSAGE_SIZE);
    const int decoded_size =
        COBS_decode(transmitted.data(), static_cast<uint8_t>(transmitted.size() - 1), decoded.data(),
                    static_cast<uint8_t>(decoded.size()));
    CHECK(decoded_size >= 8);
    if (decoded_size < 8) {
        return {};
    }
    decoded.resize(static_cast<size_t>(decoded_size));

    uint32_t received_crc;
    std::memcpy(&received_crc, decoded.data() + decoded.size() - sizeof(received_crc), sizeof(received_crc));
    CHECK(crc32(decoded.data(), decoded.size() - sizeof(received_crc)) == received_crc);
    return decoded;
}

static void test_valid_command_dispatches_and_responds() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, encode_request(0x42, 0, 1, {0x41}));

    CHECK(handler_calls == 1);
    const std::vector<uint8_t> response = decode_transmission();
    CHECK(response.size() == 9);
    if (response.size() == 9) {
        CHECK(response[0] == 0x42);
        CHECK(response[1] == 0);
        CHECK(response[2] == 1);
        CHECK(response[3] == 1);
        CHECK(response[4] == 0x42);
    }
}

static void test_unknown_command_returns_exception() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, encode_request(0x42, 2, 0, {}));

    CHECK(handler_calls == 0);
    const std::vector<uint8_t> response = decode_transmission();
    CHECK(response.size() >= 8);
    if (response.size() >= 8) {
        CHECK(response[1] == 0x82);
        CHECK(std::string(response.begin() + 4, response.end() - 4).find("Invalid command") == 0);
    }
}

static void test_invalid_payload_length_returns_exception() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, encode_request(0x42, 0, 0, {}));

    CHECK(handler_calls == 0);
    const std::vector<uint8_t> response = decode_transmission();
    CHECK(response.size() >= 8);
    if (response.size() >= 8) {
        CHECK(response[1] == 0x80);
        CHECK(std::string(response.begin() + 4, response.end() - 4).find("Invalid payload length") !=
              std::string::npos);
    }
}

static void test_invalid_channel_returns_exception() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, encode_request(0x42, 1, 2, {}));

    CHECK(handler_calls == 0);
    const std::vector<uint8_t> response = decode_transmission();
    CHECK(response.size() >= 8);
    if (response.size() >= 8) {
        CHECK(response[1] == 0x81);
        CHECK(response[2] == 2);
        CHECK(std::string(response.begin() + 4, response.end() - 4).find("Invalid channel") != std::string::npos);
    }
}

static void test_wrong_address_is_ignored() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, encode_request(0x43, 0, 1, {0x41}));

    CHECK(handler_calls == 0);
    CHECK(transmitted.empty());
}

static void test_bad_crc_is_ignored_and_next_message_is_processed() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, encode_request(0x42, 0, 1, {0x41}, true));

    CHECK(handler_calls == 0);
    CHECK(transmitted.empty());

    submit_encoded(processor, encode_request(0x42, 0, 1, {0x41}));
    CHECK(handler_calls == 1);
    CHECK(!transmitted.empty());
}

static void test_short_frame_is_ignored_and_next_message_is_processed() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, {0x01, 0x02, 0x03, 0x00});

    CHECK(handler_calls == 0);
    CHECK(transmitted.empty());

    submit_encoded(processor, encode_request(0x42, 0, 1, {0x41}));
    CHECK(handler_calls == 1);
    CHECK(!transmitted.empty());
}

static void test_decoded_frame_without_header_and_crc_is_ignored() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    const uint8_t incomplete_message[] = {0x42, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06};
    std::vector<uint8_t> encoded(sizeof(incomplete_message) + 2);
    const int encoded_size =
        COBS_encode(incomplete_message, sizeof(incomplete_message), encoded.data(), static_cast<uint8_t>(encoded.size()));
    CHECK(encoded_size >= 8);
    if (encoded_size < 8) {
        return;
    }
    encoded.resize(static_cast<size_t>(encoded_size));
    submit_encoded(processor, encoded);

    CHECK(handler_calls == 0);
    CHECK(transmitted.empty());

    submit_encoded(processor, encode_request(0x42, 0, 1, {0x41}));
    CHECK(handler_calls == 1);
    CHECK(!transmitted.empty());
}

static void test_malformed_cobs_frame_is_ignored_and_next_message_is_processed() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, {0x00, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x00});

    CHECK(handler_calls == 0);
    CHECK(transmitted.empty());

    submit_encoded(processor, encode_request(0x42, 0, 1, {0x41}));
    CHECK(handler_calls == 1);
    CHECK(!transmitted.empty());
}

static void test_inconsistent_payload_length_is_ignored() {
    reset_test_state();
    BusMessageProcessor processor(0x42, test_command_tables, capture_transmission);
    submit_encoded(processor, encode_request(0x42, 0, 1, {0x41}, false, 2));

    CHECK(handler_calls == 0);
    CHECK(transmitted.empty());
}

int main() {
    test_valid_command_dispatches_and_responds();
    test_unknown_command_returns_exception();
    test_invalid_payload_length_returns_exception();
    test_invalid_channel_returns_exception();
    test_wrong_address_is_ignored();
    test_bad_crc_is_ignored_and_next_message_is_processed();
    test_short_frame_is_ignored_and_next_message_is_processed();
    test_decoded_frame_without_header_and_crc_is_ignored();
    test_malformed_cobs_frame_is_ignored_and_next_message_is_processed();
    test_inconsistent_payload_length_is_ignored();

    if (failures != 0) {
        std::fprintf(stderr, "%d message processor test(s) failed\n", failures);
        return 1;
    }

    std::puts("All message processor tests passed");
    return 0;
}
