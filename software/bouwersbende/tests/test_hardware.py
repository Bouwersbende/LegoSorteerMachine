"""The parts of our machines that differ, without a machine."""

import logging
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from bouwersbende import connect


def machine(own_data, text: str) -> None:
    (own_data / "machine.toml").write_text(text)


def gc():
    return SimpleNamespace(logger=MagicMock(), disable_servos=False, no_power_development_mode=False)


def test_without_settings_nothing_differs_from_basically(own_data):
    machine(own_data, "")
    ours = gc()
    connect.started(ours)
    assert ours.disable_servos is False
    assert connect.has_own_driver("chute") is False


def test_a_fixed_flap_uses_no_servos(own_data):
    machine(own_data, "[servo]\nfixed_closed_single_layer = true\n")
    ours = gc()
    connect.started(ours)
    assert ours.disable_servos is True


def test_a_wrong_setting_stops_start_up_with_its_name(own_data):
    machine(own_data, '[servo]\nfixed_closed_single_layer = "yes"\n')
    with pytest.raises(ValueError, match="servo.fixed_closed_single_layer"):
        connect.started(gc())


@pytest.mark.parametrize("key", ["chute", "chute_stepper"])
def test_only_the_chute_can_have_its_own_driver(own_data, key):
    machine(own_data, f"[stepper_driver_uart]\n{key} = false\n")
    assert connect.has_own_driver("chute") is True
    assert connect.has_own_driver("c_channel_2") is False


def stepper_and_settings():
    from hardware_settings.motors import MOTORS
    from hardware_settings.steppers import readStepperSettings

    motor = next(m for m in MOTORS if m.name == "chute")
    stepper = MagicMock()
    stepper.read_driver_register.side_effect = AssertionError("asked a driver that cannot answer")
    return motor, stepper, readStepperSettings(motor, {})


def test_the_engine_sets_up_a_chute_that_cannot_answer(own_data):
    from hardware.bus import MCUBusError
    from irl.config import _configureStepper

    machine(own_data, "[stepper_driver_uart]\nchute = false\n")
    motor, stepper, settings = stepper_and_settings()
    config = SimpleNamespace(default_steps_per_second=3000, acceleration_microsteps_per_second_sq=9000)
    _configureStepper(gc(), stepper, motor, config, settings)
    stepper.set_microsteps.assert_called_once_with(settings.microsteps)
    stepper.set_speed_limits.assert_called_once_with(16, 3000)
    stepper.set_acceleration.assert_called_once_with(9000)
    stepper.enable_stall_detection.assert_not_called()
    assert stepper.stallguard_enabled is False
    with pytest.raises(MCUBusError):
        stepper.read_driver_register(0)


def test_other_machines_still_check_the_chute_driver(own_data):
    from hardware.fault import HardwareFault
    from irl.config import _configureStepper

    machine(own_data, "")
    motor, stepper, settings = stepper_and_settings()
    stepper.read_driver_register = MagicMock(return_value=7)  # it took nothing
    with pytest.raises(HardwareFault):
        _configureStepper(gc(), stepper, motor, None, settings)


def test_a_pico_2_is_found_on_usb(monkeypatch):
    import serial.tools.list_ports
    from hardware.bus import MCUBus

    ports = [
        SimpleNamespace(device="pico", vid=0x2E8A, pid=0x000A),
        SimpleNamespace(device="pico2", vid=0x2E8A, pid=0x0009),
        SimpleNamespace(device="mouse", vid=0x1234, pid=0x0009),
    ]
    monkeypatch.setattr(serial.tools.list_ports, "comports", lambda: ports)
    assert MCUBus.enumerate_buses() == ["pico", "pico2"]


def test_an_old_first_bin_center_is_the_middle_of_the_bin(own_data, monkeypatch):
    import irl.bin_layout
    from hardware_settings.chute import readChuteSettings, saveChuteSettings

    layout = SimpleNamespace(layers=[SimpleNamespace(sections=[["small"] * 3] * 6)])
    monkeypatch.setattr(irl.bin_layout, "getBinLayout", lambda: layout)
    machine(own_data, "[chute]\nfirst_bin_center = 20.0\npillar_width_deg = 6.0\n")
    settings = readChuteSettings()  # sections of 54 degrees, bins of 18
    assert settings.first_section_offset_deg == pytest.approx(11.0)
    saveChuteSettings({"first_bin_center": 20.0})  # saving it unchanged moves nothing
    assert readChuteSettings().first_section_offset_deg == pytest.approx(11.0)
    saveChuteSettings({"first_section_offset_deg": 5.0})
    assert readChuteSettings().first_section_offset_deg == pytest.approx(5.0)


class FakeSession:
    def __init__(self, providers):
        self.providers = providers

    def get_providers(self):
        return self.providers

    def get_inputs(self):
        return [SimpleNamespace(name="images")]


@pytest.mark.parametrize("used, warned", [
    (["CUDAExecutionProvider", "CPUExecutionProvider"], False),
    (["CPUExecutionProvider"], True),
])
def test_an_onnx_model_runs_on_the_card_or_says_why_not(monkeypatch, caplog, used, warned):
    import vision.ml.onnx as onnx
    from bouwersbende.hardware import detection

    monkeypatch.setattr(onnx, "_make_session", lambda path: FakeSession(used))
    monkeypatch.setattr(detection, "has_nvidia_card", lambda: True)
    with caplog.at_level(logging.INFO):
        runtime = connect.detection_runtime(
            model_path="model.onnx", imgsz=320, core_mask_name="CORE_0", conf_threshold=0.3)
    assert isinstance(runtime, detection.OnnxYoloRuntime)
    assert runtime.conf_threshold == 0.3
    assert ("much slower" in caplog.text) is warned


def test_the_card_is_asked_for_first(monkeypatch):
    from vision.ml.onnx import _make_session

    ort = MagicMock()
    ort.get_available_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    _make_session("model.onnx")
    assert ort.InferenceSession.call_args.kwargs["providers"][0] == "CUDAExecutionProvider"


def test_an_rknn_model_still_runs_on_the_orange_pi(monkeypatch):
    import vision.ml.rknn as rknn
    from bouwersbende.hardware import detection

    monkeypatch.setattr(rknn, "RknnYoloProcessor", MagicMock())
    runtime = connect.detection_runtime(model_path="model.rknn", imgsz=320, core_mask_name="CORE_0")
    assert not isinstance(runtime, detection.OnnxYoloRuntime)
