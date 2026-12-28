# Firmware for our hand-wired Pico 2 board, with Basically's sources and SDK.
ENGINE := ../../../firmware/sorter_interface_firmware
PICO_BOARD ?= pico2
DEPS = $(abspath $(ENGINE))/.pico-deps

.PHONY: build
build:
	$(MAKE) -C $(ENGINE) setup
	cmake -S $(ENGINE) -B build -DPICO_BOARD=$(PICO_BOARD) -DFIRMWARE_ROLE=distribution -DHW_PICO2_CUSTOM=ON \
		-DPICO_SDK_PATH=$(DEPS)/pico-sdk -DPICOTOOL_FETCH_FROM_GIT_PATH=$(DEPS)/picotool
	cmake --build build -j4
	@echo "Built: build/sorter_interface_firmware.uf2"
