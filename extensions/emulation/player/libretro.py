"""The libretro interface: what a core is asked and told.

A core is one emulator as a library. This loads it, answers what it asks, and
passes its picture, its sound and its questions about the controls on to the
rest of the player. Nothing here knows about windows.
"""

from __future__ import annotations

import ctypes as C
import os
import sys
from pathlib import Path

# ── the numbers of libretro.h ────────────────────────────────────────────────
EXPERIMENTAL = 0x10000
(SET_ROTATION, GET_OVERSCAN, GET_CAN_DUPE) = 1, 2, 3
SET_MESSAGE, SHUTDOWN, SET_PERFORMANCE_LEVEL, GET_SYSTEM_DIRECTORY, SET_PIXEL_FORMAT = 6, 7, 8, 9, 10
SET_INPUT_DESCRIPTORS, SET_KEYBOARD_CALLBACK, SET_DISK_CONTROL_INTERFACE, SET_HW_RENDER = 11, 12, 13, 14
GET_VARIABLE, SET_VARIABLES, GET_VARIABLE_UPDATE, SET_SUPPORT_NO_GAME, GET_LIBRETRO_PATH = 15, 16, 17, 18, 19
SET_FRAME_TIME_CALLBACK, SET_AUDIO_CALLBACK, GET_RUMBLE_INTERFACE, GET_INPUT_DEVICE_CAPABILITIES = 21, 22, 23, 24
GET_LOG_INTERFACE, GET_CORE_ASSETS_DIRECTORY, GET_SAVE_DIRECTORY, SET_SYSTEM_AV_INFO = 27, 30, 31, 32
SET_SUBSYSTEM_INFO, SET_CONTROLLER_INFO, SET_GEOMETRY, GET_USERNAME, GET_LANGUAGE = 34, 35, 37, 38, 39
SET_SERIALIZATION_QUIRKS = 44
GET_AUDIO_VIDEO_ENABLE, GET_FASTFORWARDING, GET_INPUT_BITMASKS = 47 | EXPERIMENTAL, 49 | EXPERIMENTAL, 51 | EXPERIMENTAL
GET_CORE_OPTIONS_VERSION, SET_CORE_OPTIONS, SET_CORE_OPTIONS_INTL, SET_CORE_OPTIONS_DISPLAY = 52, 53, 54, 55
GET_PREFERRED_HW_RENDER, GET_DISK_CONTROL_INTERFACE_VERSION, SET_DISK_CONTROL_EXT_INTERFACE = 56, 57, 58
GET_MESSAGE_INTERFACE_VERSION, SET_MESSAGE_EXT, GET_INPUT_MAX_USERS = 59, 60, 61
SET_CORE_OPTIONS_V2, SET_CORE_OPTIONS_V2_INTL, SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK, SET_VARIABLE = 67, 68, 69, 70

HW_NONE, HW_OPENGL, HW_OPENGLES2, HW_OPENGL_CORE, HW_OPENGLES3, HW_OPENGLES_VERSION = 0, 1, 2, 3, 4, 5
HW_FRAME = C.c_void_p(-1).value

JOYPAD, MOUSE, KEYBOARD, LIGHTGUN, ANALOG, POINTER = 1, 2, 3, 4, 5, 6
MASK = 256
PIXEL_1555, PIXEL_XRGB, PIXEL_565 = 0, 1, 2
MEMORY_SAVE, MEMORY_RTC = 0, 1
#: ``retro_language``
LANGUAGES = {"en": 0, "ja": 1, "fr": 2, "es": 3, "de": 4, "it": 5, "nl": 6, "pt": 7, "ru": 8, "ko": 9, "zh": 12, "pl": 14, "tr": 17}

# ── its structures ───────────────────────────────────────────────────────────
ENVIRONMENT = C.CFUNCTYPE(C.c_bool, C.c_uint, C.c_void_p)
VIDEO = C.CFUNCTYPE(None, C.c_void_p, C.c_uint, C.c_uint, C.c_size_t)
AUDIO = C.CFUNCTYPE(None, C.c_int16, C.c_int16)
AUDIO_BATCH = C.CFUNCTYPE(C.c_size_t, C.c_void_p, C.c_size_t)
INPUT_POLL = C.CFUNCTYPE(None)
INPUT_STATE = C.CFUNCTYPE(C.c_int16, C.c_uint, C.c_uint, C.c_uint, C.c_uint)
# Told the level, the format and what goes into it. The function has any number
# of the last; on the systems Playrax runs on, the first few arrive the same way
# as if they had been declared.
LOG = C.CFUNCTYPE(None, C.c_int, C.c_char_p, C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p)
_libc = C.CDLL(None)


class SystemInfo(C.Structure):
    _fields_ = [("library_name", C.c_char_p), ("library_version", C.c_char_p), ("valid_extensions", C.c_char_p),
                ("need_fullpath", C.c_bool), ("block_extract", C.c_bool)]


class Geometry(C.Structure):
    _fields_ = [("base_width", C.c_uint), ("base_height", C.c_uint), ("max_width", C.c_uint), ("max_height", C.c_uint),
                ("aspect_ratio", C.c_float)]


class Timing(C.Structure):
    _fields_ = [("fps", C.c_double), ("sample_rate", C.c_double)]


class AvInfo(C.Structure):
    _fields_ = [("geometry", Geometry), ("timing", Timing)]


class GameInfo(C.Structure):
    _fields_ = [("path", C.c_char_p), ("data", C.c_void_p), ("size", C.c_size_t), ("meta", C.c_char_p)]


class Variable(C.Structure):
    _fields_ = [("key", C.c_char_p), ("value", C.c_char_p)]


class OptionValue(C.Structure):
    _fields_ = [("value", C.c_char_p), ("label", C.c_char_p)]


class Option(C.Structure):                                    # the first kind
    _fields_ = [("key", C.c_char_p), ("desc", C.c_char_p), ("info", C.c_char_p), ("values", OptionValue * 128), ("default_value", C.c_char_p)]


class Option2(C.Structure):
    _fields_ = [("key", C.c_char_p), ("desc", C.c_char_p), ("desc_categorized", C.c_char_p), ("info", C.c_char_p),
                ("info_categorized", C.c_char_p), ("category_key", C.c_char_p), ("values", OptionValue * 128), ("default_value", C.c_char_p)]


class Options2(C.Structure):
    _fields_ = [("categories", C.c_void_p), ("definitions", C.POINTER(Option2))]


class Intl(C.Structure):
    _fields_ = [("us", C.c_void_p), ("local", C.c_void_p)]


class HwRender(C.Structure):
    _fields_ = [("context_type", C.c_int), ("context_reset", C.c_void_p), ("get_current_framebuffer", C.c_void_p),
                ("get_proc_address", C.c_void_p), ("depth", C.c_bool), ("stencil", C.c_bool), ("bottom_left_origin", C.c_bool),
                ("version_major", C.c_uint), ("version_minor", C.c_uint), ("cache_context", C.c_bool),
                ("context_destroy", C.c_void_p), ("debug_context", C.c_bool)]


class Message(C.Structure):
    _fields_ = [("msg", C.c_char_p), ("frames", C.c_uint)]


class MessageExt(C.Structure):
    _fields_ = [("msg", C.c_char_p), ("duration", C.c_uint), ("priority", C.c_uint), ("level", C.c_int), ("target", C.c_int),
                ("type", C.c_int), ("progress", C.c_int8)]


class DiskControl(C.Structure):
    _fields_ = [("set_eject_state", C.CFUNCTYPE(C.c_bool, C.c_bool)), ("get_eject_state", C.CFUNCTYPE(C.c_bool)),
                ("get_image_index", C.CFUNCTYPE(C.c_uint)), ("set_image_index", C.CFUNCTYPE(C.c_bool, C.c_uint)),
                ("get_num_images", C.CFUNCTYPE(C.c_uint))]


GET_FRAMEBUFFER = C.CFUNCTYPE(C.c_size_t)
GET_PROC = C.CFUNCTYPE(C.c_void_p, C.c_char_p)
RUMBLE = C.CFUNCTYPE(C.c_bool, C.c_uint, C.c_int, C.c_uint16)
KEY_EVENT = C.CFUNCTYPE(None, C.c_bool, C.c_uint, C.c_uint32, C.c_uint16)
FRAME_TIME = C.CFUNCTYPE(None, C.c_int64)


class FrameTime(C.Structure):
    _fields_ = [("callback", FRAME_TIME), ("reference", C.c_int64)]


class AudioCallback(C.Structure):
    _fields_ = [("callback", C.CFUNCTYPE(None)), ("set_state", C.CFUNCTYPE(None, C.c_bool))]


def _text(value: bytes | None) -> str:
    return value.decode("utf-8", "replace") if value else ""


class Core:
    """One core, loaded, with one game.

    ``host`` is what has the window: it is given ``video(data, width, height,
    pitch)``, ``audio(bytes)``, ``input(port, device, index, id)``, ``poll()``,
    ``hardware(request)``, ``proc(name)``, ``framebuffer()``, ``rumble(port,
    strong, strength)``, ``message(text, seconds)`` and ``shutdown()``.
    """

    def __init__(self, path: Path, host, *, system: Path, saves: Path, chosen: dict | None = None, language: str = "en"):
        self.path, self.host = Path(path), host
        self.system, self.saves = Path(system), Path(saves)
        self.chosen = dict(chosen or {})                      # {option: value} somebody set
        self.language = LANGUAGES.get(language[:2], 0)
        self.pixel = PIXEL_1555
        self.rotation = 0
        #: ``{key: {"name", "values": [(value, label)], "default", "value", "shown"}}`` in the order the core gave them.
        self.options: dict[str, dict] = {}
        self._options_changed = False
        self._texts: dict[str, C.c_char_p] = {}
        self._paths = {}
        self.hw: HwRender | None = None
        self.hw_type = HW_NONE
        self.keyboard = None
        self.disks: DiskControl | None = None
        self.frame_time: FrameTime | None = None
        self.audio_callback: AudioCallback | None = None
        self.quirks = 0
        self.info = SystemInfo()
        self.av = AvInfo()
        self.loaded = False
        self.fast = False

        self.lib = C.CDLL(str(self.path), mode=os.RTLD_NOW | os.RTLD_LOCAL)
        self._declare()
        # Kept for as long as the core is: it has only the addresses.
        self._environment = ENVIRONMENT(self._env)
        self._video = VIDEO(self._frame)
        self._audio = AUDIO(self._sample)
        self._audio_batch = AUDIO_BATCH(self._batch)
        self._poll = INPUT_POLL(host.poll)
        self._state = INPUT_STATE(host.input)
        self._log = LOG(self._said)
        self._get_framebuffer = GET_FRAMEBUFFER(lambda: host.framebuffer())
        self._get_proc = GET_PROC(lambda name: host.proc(name))
        self._rumble = RUMBLE(lambda port, effect, strength: bool(host.rumble(port, effect == 0, strength)))
        self._samples = bytearray()

        lib = self.lib
        # In this order, as RetroArch does it: some cores have nothing to hand a callback to before they are started.
        lib.retro_set_environment(self._environment)
        lib.retro_init()
        lib.retro_set_video_refresh(self._video)
        lib.retro_set_audio_sample(self._audio)
        lib.retro_set_audio_sample_batch(self._audio_batch)
        lib.retro_set_input_poll(self._poll)
        lib.retro_set_input_state(self._state)
        lib.retro_get_system_info(C.byref(self.info))

    def _declare(self) -> None:
        lib = self.lib
        for name, result, *takes in (
                ("retro_set_environment", None, ENVIRONMENT), ("retro_set_video_refresh", None, VIDEO), ("retro_set_audio_sample", None, AUDIO),
                ("retro_set_audio_sample_batch", None, AUDIO_BATCH), ("retro_set_input_poll", None, INPUT_POLL), ("retro_set_input_state", None, INPUT_STATE),
                ("retro_init", None), ("retro_deinit", None), ("retro_get_system_info", None, C.POINTER(SystemInfo)),
                ("retro_get_system_av_info", None, C.POINTER(AvInfo)), ("retro_load_game", C.c_bool, C.POINTER(GameInfo)), ("retro_unload_game", None),
                ("retro_run", None), ("retro_reset", None), ("retro_serialize_size", C.c_size_t), ("retro_serialize", C.c_bool, C.c_void_p, C.c_size_t),
                ("retro_unserialize", C.c_bool, C.c_void_p, C.c_size_t), ("retro_get_memory_data", C.c_void_p, C.c_uint),
                ("retro_get_memory_size", C.c_size_t, C.c_uint), ("retro_set_controller_port_device", None, C.c_uint, C.c_uint)):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = result, takes

    @property
    def name(self) -> str:
        return _text(self.info.library_name)

    @property
    def extensions(self) -> list[str]:
        return ["." + e for e in _text(self.info.valid_extensions).lower().split("|") if e]

    # ── the game ─────────────────────────────────────────────────────────
    def load(self, content: Path) -> bool:
        info = GameInfo(path=os.fsencode(str(content)))
        if not self.info.need_fullpath:
            data = Path(content).read_bytes()
            self._data = C.create_string_buffer(data, len(data))
            info.data, info.size = C.cast(self._data, C.c_void_p), len(data)
        self._game = info
        if not self.lib.retro_load_game(C.byref(info)):
            return False
        self.loaded = True
        self.lib.retro_get_system_av_info(C.byref(self.av))
        return True

    def run(self) -> None:
        if self.frame_time is not None:
            self.frame_time.callback(self.frame_time.reference)
        if self.audio_callback is not None and self.audio_callback.callback:
            self.audio_callback.callback()
        self.lib.retro_run()
        if self._samples:
            self.host.audio(bytes(self._samples))
            self._samples.clear()

    def reset(self) -> None:
        self.lib.retro_reset()

    def plug(self, port: int, device: int = JOYPAD) -> None:
        self.lib.retro_set_controller_port_device(port, device)

    def close(self) -> None:
        """Unload the game and the core. What the game saved has to have been written before."""
        try:
            if self.loaded:
                self.lib.retro_unload_game()
                self.loaded = False
            self.lib.retro_deinit()
        except OSError:
            pass

    # ── states and saves ─────────────────────────────────────────────────
    def state(self) -> bytes | None:
        size = self.lib.retro_serialize_size()
        if not size:
            return None
        data = C.create_string_buffer(size)
        return data.raw if self.lib.retro_serialize(data, size) else None

    def restore(self, data: bytes) -> bool:
        size = self.lib.retro_serialize_size()
        if not size:
            return False
        if len(data) < size:                                   # some grow; one that was made earlier is padded
            data = data + bytes(size - len(data))
        return bool(self.lib.retro_unserialize(C.create_string_buffer(data, len(data)), len(data)))

    def memory(self, which: int = MEMORY_SAVE) -> bytes:
        size, data = self.lib.retro_get_memory_size(which), self.lib.retro_get_memory_data(which)
        return C.string_at(data, size) if size and data else b""

    def put_memory(self, data: bytes, which: int = MEMORY_SAVE) -> None:
        size, there = self.lib.retro_get_memory_size(which), self.lib.retro_get_memory_data(which)
        if size and there and data:
            C.memmove(there, data, min(size, len(data)))

    # ── options ──────────────────────────────────────────────────────────
    def set_option(self, key: str, value: str) -> None:
        option = self.options.get(key)
        if option is None or value not in [v for v, _ in option["values"]]:
            return
        self.chosen[key] = option["value"] = value
        self._options_changed = True

    def _option(self, key: str, name: str, values: list, default: str) -> None:
        if not values:
            return
        allowed = [v for v, _ in values]
        default = default if default in allowed else allowed[0]
        value = self.chosen.get(key, default)
        self.options[key] = {"name": name, "values": values, "default": default, "value": value if value in allowed else default, "shown": True}

    def _read_values(self, pointer) -> list:
        out = []
        for i in range(128):
            entry = pointer[i]
            if not entry.value:
                break
            value = _text(entry.value)
            out.append((value, _text(entry.label) or value))
        return out

    def _read_options(self, address: int, kind) -> None:
        definitions = C.cast(address, C.POINTER(kind))
        i = 0
        while definitions[i].key:
            entry = definitions[i]
            self._option(_text(entry.key), _text(entry.desc), self._read_values(entry.values), _text(entry.default_value))
            i += 1

    def _read_options2(self, address: int) -> None:
        said = C.cast(address, C.POINTER(Options2))[0]
        i = 0
        while said.definitions[i].key:
            entry = said.definitions[i]
            self._option(_text(entry.key), _text(entry.desc), self._read_values(entry.values), _text(entry.default_value))
            i += 1

    # ── what it asks ─────────────────────────────────────────────────────
    def _string(self, text: str) -> C.c_char_p:
        held = self._texts.get(text)
        if held is None:
            held = self._texts[text] = C.c_char_p(text.encode("utf-8", "surrogateescape"))
        return held

    def _write(self, data: int, kind, value) -> None:
        C.cast(data, C.POINTER(kind))[0] = value

    def _env(self, command: int, data) -> bool:
        try:
            return self._answer(command, data)
        except Exception as exc:                               # an exception must not go back into the core
            print(f"player: question {command} of the core: {exc}", file=sys.stderr)
            return False

    def _answer(self, command: int, data) -> bool:
        if command == GET_CAN_DUPE:
            self._write(data, C.c_bool, True)
        elif command == GET_OVERSCAN:
            self._write(data, C.c_bool, False)
        elif command == SET_PIXEL_FORMAT:
            self.pixel = C.cast(data, C.POINTER(C.c_int))[0]
        elif command in (GET_SYSTEM_DIRECTORY, GET_CORE_ASSETS_DIRECTORY):
            self._write(data, C.c_char_p, self._string(str(self.system)))
        elif command == GET_SAVE_DIRECTORY:
            self._write(data, C.c_char_p, self._string(str(self.saves)))
        elif command == GET_LIBRETRO_PATH:
            self._write(data, C.c_char_p, self._string(str(self.path)))
        elif command == GET_LANGUAGE:
            self._write(data, C.c_uint, self.language)
        elif command == GET_USERNAME:
            self._write(data, C.c_char_p, self._string("Player"))
        elif command == SET_ROTATION:
            self.rotation = C.cast(data, C.POINTER(C.c_uint))[0]
        elif command == GET_LOG_INTERFACE:
            self._write(data, C.c_void_p, C.cast(self._log, C.c_void_p))
        elif command == GET_VARIABLE:
            asked = C.cast(data, C.POINTER(Variable))
            option = self.options.get(_text(asked[0].key))
            if option is None:
                asked[0].value = None
                return False
            asked[0].value = self._string(option["value"])
        elif command == GET_VARIABLE_UPDATE:
            self._write(data, C.c_bool, self._options_changed)
            self._options_changed = False
        elif command == SET_VARIABLES:
            listed = C.cast(data, C.POINTER(Variable))
            i = 0
            while listed[i].key:
                name, _, values = _text(listed[i].value).partition("; ")
                choices = values.split("|")
                self._option(_text(listed[i].key), name, [(v, v) for v in choices], choices[0] if choices else "")
                i += 1
        elif command == SET_VARIABLE:
            if not data:
                return True
            told = C.cast(data, C.POINTER(Variable))[0]
            self.set_option(_text(told.key), _text(told.value))
        elif command == GET_CORE_OPTIONS_VERSION:
            self._write(data, C.c_uint, 2)
        elif command == SET_CORE_OPTIONS:
            self._read_options(data, Option)
        elif command == SET_CORE_OPTIONS_INTL:
            self._read_options(C.cast(data, C.POINTER(Intl))[0].us, Option)
        elif command == SET_CORE_OPTIONS_V2:
            self._read_options2(data)
        elif command == SET_CORE_OPTIONS_V2_INTL:
            self._read_options2(C.cast(data, C.POINTER(Intl))[0].us)
        elif command == SET_CORE_OPTIONS_DISPLAY:
            class Display(C.Structure):
                _fields_ = [("key", C.c_char_p), ("visible", C.c_bool)]
            if data:
                told = C.cast(data, C.POINTER(Display))[0]
                option = self.options.get(_text(told.key))
                if option is not None:
                    option["shown"] = bool(told.visible)
        elif command == SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK:
            return True
        elif command == GET_PREFERRED_HW_RENDER:
            self._write(data, C.c_uint, HW_OPENGL_CORE)
        elif command == SET_HW_RENDER:
            request = C.cast(data, C.POINTER(HwRender))
            kind = request[0].context_type
            if kind not in (HW_OPENGL, HW_OPENGL_CORE, HW_OPENGLES2, HW_OPENGLES3, HW_OPENGLES_VERSION):
                return False                                   # Vulkan and Direct3D are not offered
            if not self.host.hardware(request[0]):
                return False
            request[0].get_current_framebuffer = C.cast(self._get_framebuffer, C.c_void_p).value
            request[0].get_proc_address = C.cast(self._get_proc, C.c_void_p).value
            self.hw_type = kind
            self.hw = HwRender()
            C.memmove(C.byref(self.hw), C.byref(request[0]), C.sizeof(HwRender))
        elif command == SET_SYSTEM_AV_INFO:
            C.memmove(C.byref(self.av), data, C.sizeof(AvInfo))
            self.host.resized(True)
        elif command == SET_GEOMETRY:
            said = C.cast(data, C.POINTER(Geometry))[0]
            self.av.geometry.base_width, self.av.geometry.base_height = said.base_width, said.base_height
            self.av.geometry.aspect_ratio = said.aspect_ratio
            self.host.resized(False)
        elif command == SET_KEYBOARD_CALLBACK:
            address = C.cast(data, C.POINTER(C.c_void_p))[0]
            self.keyboard = KEY_EVENT(address) if address else None
        elif command in (SET_DISK_CONTROL_INTERFACE, SET_DISK_CONTROL_EXT_INTERFACE):
            self.disks = DiskControl()
            C.memmove(C.byref(self.disks), data, C.sizeof(DiskControl))
        elif command == GET_DISK_CONTROL_INTERFACE_VERSION:
            self._write(data, C.c_uint, 0)
        elif command == SET_FRAME_TIME_CALLBACK:
            self.frame_time = FrameTime()
            C.memmove(C.byref(self.frame_time), data, C.sizeof(FrameTime))
        elif command == SET_AUDIO_CALLBACK:
            self.audio_callback = AudioCallback()
            C.memmove(C.byref(self.audio_callback), data, C.sizeof(AudioCallback))
        elif command == GET_RUMBLE_INTERFACE:
            self._write(data, C.c_void_p, C.cast(self._rumble, C.c_void_p))
        elif command == GET_INPUT_DEVICE_CAPABILITIES:
            self._write(data, C.c_uint64, 1 << JOYPAD | 1 << ANALOG | 1 << MOUSE | 1 << KEYBOARD | 1 << POINTER)
        elif command == GET_INPUT_BITMASKS:
            if data:
                self._write(data, C.c_bool, True)
        elif command == GET_INPUT_MAX_USERS:
            self._write(data, C.c_uint, 4)
        elif command == GET_AUDIO_VIDEO_ENABLE:
            self._write(data, C.c_int, 3)
        elif command == GET_FASTFORWARDING:
            self._write(data, C.c_bool, self.fast)
        elif command == GET_MESSAGE_INTERFACE_VERSION:
            self._write(data, C.c_uint, 1)
        elif command == SET_MESSAGE:
            said = C.cast(data, C.POINTER(Message))[0]
            self.host.message(_text(said.msg), said.frames / 60)
        elif command == SET_MESSAGE_EXT:
            said = C.cast(data, C.POINTER(MessageExt))[0]
            if said.target != 1:                               # not one meant for the log alone
                self.host.message(_text(said.msg), said.duration / 1000)
        elif command == SET_SERIALIZATION_QUIRKS:
            self.quirks = C.cast(data, C.POINTER(C.c_uint64))[0]
        elif command == SHUTDOWN:
            self.host.shutdown()
        elif command in (SET_PERFORMANCE_LEVEL, SET_INPUT_DESCRIPTORS, SET_CONTROLLER_INFO, SET_SUBSYSTEM_INFO, SET_SUPPORT_NO_GAME):
            return True
        else:
            return False
        return True

    def _said(self, level: int, message: bytes, *args) -> None:
        if level < 2 or not message:                            # warnings and errors only
            return
        # Filled in only where there is no more to fill in than was taken, and nothing but words and whole numbers.
        wanted = message.replace(b"%%", b"")
        if 0 < wanted.count(b"%") <= len(args) and not any(c in wanted for c in (b"%f", b"%.", b"%g", b"%*")):
            out = C.create_string_buffer(2048)
            _libc.snprintf(out, len(out), message, *(C.c_void_p(a) for a in args))
            message = out.value
        print("core:", message.decode("utf-8", "replace").rstrip(), file=sys.stderr)

    # ── what it gives ────────────────────────────────────────────────────
    def _frame(self, data, width: int, height: int, pitch: int) -> None:
        self.host.video(data, width, height, pitch)

    def _sample(self, left: int, right: int) -> None:
        self._samples += left.to_bytes(2, "little", signed=True) + right.to_bytes(2, "little", signed=True)

    def _batch(self, data, frames: int) -> int:
        if data and frames:
            self._samples += C.string_at(data, frames * 4)
        return frames
