"""What is to be heard: messages somebody has spoken, one at a time, speaking one, and the bell for a call."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal


def silent() -> bool:
    """Whether this Playrax is not to be heard: see its own ``PLAYRAX_SILENT``."""
    return os.environ.get("PLAYRAX_SILENT", "").strip() not in ("", "0") or os.environ.get("QT_QPA_PLATFORM") == "offscreen"


class Voice(QObject):
    moved = Signal()
    failed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.playing = ""                         # the message that is to be heard now
        self._last = ""
        self._player = self._out = None

    def _made(self):
        if self._player is None:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._player, self._out = QMediaPlayer(self), QAudioOutput(self)
            self._player.setAudioOutput(self._out)
            self._out.setMuted(silent())
            self._player.positionChanged.connect(lambda _p: self.moved.emit())
            self._player.mediaStatusChanged.connect(self._state)
            self._player.errorOccurred.connect(lambda *_: (self.stop(), self.failed.emit()))
        return self._player

    def _state(self, state) -> None:
        if state == type(self._player).MediaStatus.EndOfMedia:
            self.stop()

    def toggle(self, id: str, file: str) -> None:
        player = self._made()
        if self.playing == id:
            player.pause()
            self.playing = ""
        else:
            if self._last != id:
                player.setSource(QUrl.fromLocalFile(file))
                self._last = id
            self.playing = id
            player.play()
        self.moved.emit()

    def seek(self, id: str, share: float) -> None:
        if self._player is not None and self._last == id and self._player.duration():
            self._player.setPosition(round(self._player.duration() * max(0.0, min(1.0, share))))

    def share(self, id: str) -> float:
        return self._player.position() / self._player.duration() if self._player is not None and self._last == id and self._player.duration() else 0.0

    def stop(self) -> None:
        self.playing = self._last = ""
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
        self.moved.emit()


class Spoken(QObject):
    """Speaking a message. ``done`` has the file, how long it is in milliseconds, and how loud it was from one moment to the next."""

    changed = Signal()
    done = Signal(str, int, list)
    failed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on = False
        self._session = self._recorder = self._input = self._ear = None
        self._since, self._wave, self._keep, self._file = 0.0, [], False, ""
        self._clock = QTimer(self)
        self._clock.setInterval(100)
        self._clock.timeout.connect(self.changed)

    @property
    def long(self) -> float:
        return (time.monotonic() - self._since) * 1000 if self.on else 0.0

    def start(self, folder: Path | None = None) -> None:
        from PySide6.QtMultimedia import QAudioInput, QMediaCaptureSession, QMediaDevices, QMediaFormat, QMediaRecorder
        if QMediaDevices.defaultAudioInput().isNull():
            self.failed.emit()
            return
        self._session, self._input, self._recorder = QMediaCaptureSession(self), QAudioInput(self), QMediaRecorder(self)
        self._session.setAudioInput(self._input)
        self._session.setRecorder(self._recorder)
        kind = QMediaFormat(QMediaFormat.FileFormat.Ogg)
        kind.setAudioCodec(QMediaFormat.AudioCodec.Opus)
        self._recorder.setMediaFormat(kind)
        self._recorder.setAudioChannelCount(1)
        self._recorder.setAudioSampleRate(48000)
        self._recorder.setAudioBitRate(32000)
        self._file = tempfile.mkstemp(suffix=".ogg", dir=folder or os.environ.get("XDG_RUNTIME_DIR") or None)[1]
        self._recorder.setOutputLocation(QUrl.fromLocalFile(self._file))
        self._recorder.recorderStateChanged.connect(self._state)
        self._recorder.errorOccurred.connect(lambda *_: self._wrong())
        self._wave, self._since, self.on = [], time.monotonic(), True
        self._listen()
        self._recorder.record()
        self._clock.start()
        self.changed.emit()

    def _listen(self) -> None:
        """How loud it is, for the wave under it. The recorder does not say."""
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        kind = QAudioFormat()
        kind.setSampleRate(8000)
        kind.setChannelCount(1)
        kind.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        from array import array
        try:
            self._ear = QAudioSource(QMediaDevices.defaultAudioInput(), kind, self)
            source = self._ear.start()

            def heard() -> None:
                raw = bytes(source.readAll())
                some = array("h", raw[:len(raw) // 2 * 2])
                if some:
                    self._wave.append(min(1024, max(map(abs, some)) * 1024 // 20000))
            source.readyRead.connect(heard)
        except (RuntimeError, TypeError, AttributeError):
            self._ear = None

    def stop(self, *, keep: bool = True) -> None:
        if not self.on:
            return
        self._keep, self._took = keep, round(self.long)
        self.on = False
        self._clock.stop()
        if self._ear is not None:
            self._ear.stop()
        self._recorder.stop()
        self.changed.emit()

    def _wrong(self) -> None:
        if self.on:
            self.stop(keep=False)
        self.failed.emit()

    def _state(self, state) -> None:
        if state != type(self._recorder).RecorderState.StoppedState or self.on:
            return
        session, self._session, self._recorder, self._input = self._session, None, None, None
        file, wave = self._file, self._wave
        many = min(100, len(wave))
        wave = [max(wave[i * len(wave) // many:(i + 1) * len(wave) // many] or [0]) for i in range(many)] if many else []
        if self._keep and Path(file).stat().st_size > 200:
            self.done.emit(file, self._took, wave)
        else:
            Path(file).unlink(missing_ok=True)
        if session is not None:
            session.deleteLater()


class Bell(QObject):
    """Rings while somebody calls."""

    def __init__(self, file: Path, parent=None):
        super().__init__(parent)
        self._file, self._sound = file, None

    def ring(self, on: bool) -> None:
        if on and self._sound is None and not silent() and self._file.is_file():
            from PySide6.QtMultimedia import QSoundEffect
            self._sound = QSoundEffect(self)
            self._sound.setSource(QUrl.fromLocalFile(str(self._file)))
            self._sound.setLoopCount(12)
            self._sound.setVolume(0.6)
            self._sound.play()
        elif not on and self._sound is not None:
            self._sound.stop()
            self._sound.deleteLater()
            self._sound = None


__all__ = ["Bell", "Spoken", "Voice", "silent"]
