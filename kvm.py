#! /usr/bin/env python3
from collections import deque
import logging
import asyncio
import glob
import yaml
import sys
import gi
import os
import serial.tools.list_ports

gi.require_version("Gtk", "3.0")
gi.require_version("Gst", "1.0")

from gi.events import GLibEventLoopPolicy

from gi.repository import Gtk, Gdk, Gst

import rp2040kvm

ABS_MOUSE_MAX = ((1 << 15) - 1)

Gst.init(sys.argv)

logging.basicConfig(stream=sys.stdout, level=logging.WARNING)

logger = logging.getLogger(__name__)


class KVMApp:

    def __init__(self, app):

        builder = Gtk.Builder()
        assert builder.add_from_file("kvm.glade")
        self._main_window = builder.get_object("kvn_window")
        assert self._main_window
        self._main_window.set_application(app)
        self._main_window.connect("key-press-event", self._on_key_press_event)
        self._main_window.connect(
            "key-release-event", self._on_key_release_event
        )

        self._serial_liststore = Gtk.ListStore(str, object)
        self._camdev_liststore = Gtk.ListStore(str, object)

        self._refresh_btn = builder.get_object("refresh_btn")
        self._audio_toggle = builder.get_object("audio_toggle")

        self._serials_dropdown = builder.get_object("serials_dropdown")
        self._camdevs_dropdown = builder.get_object("camdevs_dropdown")

        self._controls = [
            self._serials_dropdown,
            self._camdevs_dropdown,
            self._refresh_btn,
            self._audio_toggle,
        ]

        self._queue = deque()
        self._input_future = None
        self._serials_dropdown.set_model(self._serial_liststore)
        self._camdevs_dropdown.set_model(self._camdev_liststore)

        self._box = builder.get_object("box")
        self._box.connect("enter-notify-event", self._on_enter_notify_event)
        self._box.connect("leave-notify-event", self._on_leave_notify_event)
        self._box.connect("motion-notify-event", self._on_motion_notify_event)
        self._box.connect("button-press-event", self._on_button_event)
        self._box.connect("button-release-event", self._on_button_event)
        self._audio_toggle.connect("toggled", self._on_audio_toggle)
        self._refresh_btn.connect("clicked", self._on_refresh_click)

        self._wipe_current()

        self._serials_dropdown.connect("changed", lambda _: self._connect())
        self._camdevs_dropdown.connect("changed", lambda _: self._connect())

        self._box.connect("size-allocate", self._on_size_allocate)
        self._main_window.resizable = True
        self._refresh_devices()
        self._load_config()
        self._main_window.show_all()
        self._connect()

    def _load_config(self):
        if os.path.exists("config.yaml"):
            logger.info("Load config")
            self._loading = True
            try:
                with open("config.yaml") as f:
                    config = yaml.safe_load(f)
                    cam = config.get("camera")
                    if cam:
                        index = self._find_index(self._camdev_liststore, cam)
                        if index >= 0:
                            self._camdevs_dropdown.set_active(index)
                    serial = config.get("serial")
                    if serial:
                        index = self._find_index(
                            self._serial_liststore, serial
                        )
                        if index >= 0:
                            self._serials_dropdown.set_active(index)
                    self._audio_toggle.set_active(config.get("hasaudio",True))
                    loglevel = config.get("loglevel")
                    if loglevel:
                        loglevelmap = {
                            "INFO": logging.INFO,
                            "DEBUG": logging.DEBUG,
                        }
                        loglevel = loglevelmap.get(loglevel, logging.WARNING)
                        logger.setLevel(loglevel)
                        rp2040kvm.logger.setLevel(loglevel)
            except Exception as e:
                logger.error(f"Failed to load config : {e}")
            self._loading = False

    def _find_index(self, liststore, entry):
        index = 0
        for row in liststore:
            if row[1] == entry:
                return index
            index += 1
        logger.info(f"Entry {entry} not found")
        return -1

    def _save_config(self):
        if self._loading:
            return
        logger.info("Save config")
        try:
            with open("config.yaml", "w") as f:
                config = {
                    "camera": self._webcam,
                    "serial": self._inputserial,
                    "hasaudio" : self._audio_toggle.get_active(),
                }
                yaml.dump(config, f)
        except Exception as e:
            logger.error(f"Failed to save config : {e}")

    def _refresh_devices(self):
        self._loading = True
        self._camdevs_dropdown.set_active(-1)
        self._serials_dropdown.set_active(-1)
        self._camdev_liststore.clear()
        self._serial_liststore.clear()

        serialobjs = serial.tools.list_ports.comports()
        for serialobj in serialobjs:
            t = serialobj.name
            if serialobj.product:
                t += f" ({serialobj.product})"
            self._serial_liststore.append((t, serialobj.device))

        done = set()
        for cam in sorted(glob.glob("/sys/class/video4linux/*")):
            name = open(f"{cam}/name").readline().rstrip()
            if name not in done:
                done.add(name)
                cam = f"/dev/{os.path.basename(cam)}"
                logger.info(f"video: {name} = {cam}")
                self._camdev_liststore.append((name, cam))
        self._loading = False

    def _wipe_current(self):
        self._webcam = None
        self._inputserial = None
        self._pipeline = None
        self._audio_pipeline = None
        self._camwidget = None
        self._mouse_buttons = 0
        self._sinkgtkobj = None
        self._srcobj = None
        self._winsize = None
        self._camsize = None
        self._kvm = None
        self._mousepos = [0, 0]

    def _on_refresh_click(self, btn):
        logger.info("Refresh devices")
        self._disconnect_gst()
        self._wipe_current()
        self._refresh_devices()
        self._load_config()
        self._connect()

    def _on_audio_toggle(self, btn):
        if self._loading:
            return

        if self._audio_toggle.get_active():
            if not self._audio_pipeline:
                self._try_audio()
        elif self._audio_pipeline:
            logger.info("Audio off")
            self._audio_pipeline.set_state(Gst.State.NULL)
            self._audio_pipeline = None

    def _connect(self):
        if self._loading:
            return
        cam_index = self._camdevs_dropdown.get_active()
        serial_index = self._serials_dropdown.get_active()
        camdev = (
            self._camdev_liststore[cam_index][1] if cam_index >= 0 else None
        )
        inputserial = (
            self._serial_liststore[serial_index][1]
            if serial_index >= 0
            else None
        )
        self._resetup(camdev=camdev, inputserial=inputserial)

    def _get_as_modifier(self, event):
        mod = rp2040kvm.Modifier(
            has_ctrl=event.state & Gdk.ModifierType.CONTROL_MASK,
            has_shift=event.state & Gdk.ModifierType.SHIFT_MASK,
            has_alt=event.state & Gdk.ModifierType.MOD1_MASK,
            has_super=event.state & Gdk.ModifierType.SUPER_MASK,
        )
        logger.debug(f"Keyboard modifier {mod}")
        return mod

    def _do_next_async(self):
        self._input_future.result()
        if not len(self._queue):
            logger.debug("Caught up with input")
            return
        coro = self._queue.popleft()
        loop = asyncio.get_event_loop()
        self._input_future = loop.create_task(coro)
        self._input_future.add_done_callback(self._do_next_async)

    def _do_async(self, coro):
        if self._input_future:
            if not self._input_future.done():
                logger.debug("Previous input not already done, queuing")
                self._queue.append(coro)
                return
            self._input_future.result()

        loop = asyncio.get_event_loop()
        self._input_future = loop.create_task(coro)
        self._input_future.add_done_callback(self._do_next_async)

    def _on_key_press_event(self, appwin, event):
        mod = self._get_as_modifier(event)
        keycode = event.hardware_keycode

        logger.debug(f"Keyboards Down : keycode:{keycode} mod:{mod}")

        if not self._kvm:
            return

        keycode = self._kvm.translate_keycode(keycode)
        if not keycode:
            return

        self._do_async(self._kvm.press_keyboard(mod, keycode))

    def _on_key_release_event(self, appwin, event):
        mod = self._get_as_modifier(event)
        keycode = event.hardware_keycode

        logger.debug(f"Keyboard Up : keycode:{keycode} mod:{mod}")

        if not self._kvm:
            return

        keycode = self._kvm.translate_keycode(keycode)
        if not keycode:
            return

        self._do_async(self._kvm.release_keyboard(mod, keycode))

    def _on_button_event(self, appwin, event):
        if event.type == Gdk.EventType.BUTTON_RELEASE:
            self._mouse_buttons ^= event.button
        else:
            self._mouse_buttons |= event.button
        logger.debug(f"Mouse buttons : {self._mouse_buttons}")

        if not self._kvm:
            return

        self._do_async(self._kvm.update_mouse_abs(
            x=self._mousepos[0],
            y=self._mousepos[1],
            buttons=self._mouse_buttons,
        ))

    def _on_enter_notify_event(self, appwin, event):
        logger.debug("In event box, grabbing focus.")
        self._box.grab_add()
        for cnrl in self._controls:
            cnrl.set_sensitive(False)

    def _on_leave_notify_event(self, appwin, event):
        logger.debug("In event box, releasing focus.")
        self._box.grab_remove()
        for cnrl in self._controls:
            cnrl.set_sensitive(True)

    def _on_motion_notify_event(self, appwin, event):

        if not self._winsize:
            return

        if not self._camsize and not self._update_camsize():
            return

        win_aspect = self._winsize[0] / self._winsize[1]
        cam_aspect = self._camsize[0] / self._camsize[1]

        valid_width = self._winsize[0]
        valid_height = self._winsize[1]
        x_offset = 0
        y_offset = 0

        if cam_aspect > win_aspect:
            # Borders top/bottom
            valid_height = self._winsize[0] * (1 / cam_aspect)
            y_offset = (self._winsize[1] - valid_height) / 2
        elif cam_aspect < win_aspect:
            # Borders left/right
            valid_width = self._winsize[1] * cam_aspect
            x_offset = (self._winsize[0] - valid_width) / 2

        x = max(min(event.x - x_offset, valid_width), 0)
        y = max(min(event.y - y_offset, valid_height), 0)

        x = int(
            (x / valid_width)
            * ABS_MOUSE_MAX
        )
        y = int(
            (y / valid_height)
            * ABS_MOUSE_MAX
        )

        logger.debug(f"Mouse {x} {y} : {self._mouse_buttons}")

        self._mousepos[0] = x
        self._mousepos[1] = y

        if not self._kvm:
            return

        self._do_async(self._kvm.update_mouse_abs(x=x, y=y, buttons=self._mouse_buttons))

    def _update_camsize(self):
        if self._srcobj:
            caps = self._srcobj.pads[0].get_current_caps()
            if caps:
                for n in range(caps.get_size()):
                    s = caps.get_structure(n)
                    w = s.get_int("width")
                    h = s.get_int("height")
                    if w[0] and h[0]:
                        w = w[1]
                        h = h[1]
                        self._camsize = (w, h)
                        logger.debug(f"Screen map {(w,h)}")
                        return True

    def _on_size_allocate(self, wdgt, allocation):
        winsize = (allocation.width, allocation.height)
        self._setup(winsize, self._webcam, self._inputserial)

    def _resetup(self, camdev=None, inputserial=None):
        cursize = (
            self._box.get_allocated_width(),
            self._box.get_allocated_height(),
        )
        camdev = camdev if camdev else self._webcam
        inputserial = inputserial if inputserial else self._inputserial
        self._setup(cursize, camdev, inputserial)

    def _disconnect_gst(self):
        if self._audio_pipeline:
            self._audio_pipeline.set_state(Gst.State.NULL)
            self._audio_pipeline = None

        if self._camwidget:
            self._box.remove(self._camwidget)
            self._camwidget = None
            self._sinkgtkobj = None

        if self._pipeline:
            self._pipeline.set_state(Gst.State.NULL)
            self._pipeline = None
            self._srcobj = None

    def _setup(self, newwinsize, webcam, inputserial):
        logger.debug(
            f"Setup: Size:{newwinsize} Webcam:{webcam} Input:{inputserial}"
        )

        if newwinsize and (
            (self._webcam != webcam) or (webcam and not self._camwidget)
        ):
            self._disconnect_gst()

            if webcam:
                s = f"v4l2src do-timestamp=true device={webcam}\
 name=pipestart ! decodebin3 name=decodesrc ! videoconvert ! gtksink name=sinkgtkobj"
                logger.debug(f"Gstreamer : {s}")
                self._webcam = webcam
                self._try_audio()
                self._pipeline = Gst.parse_launch(s)
                self._srcobj = self._pipeline.get_by_name("pipestart")
                self._sinkgtkobj = self._pipeline.get_by_name("sinkgtkobj")
                self._camwidget = self._sinkgtkobj.props.widget
                self._box.add(self._camwidget)
                self._box.set_above_child(True)
                self._pipeline.set_state(Gst.State.PLAYING)
                self._camsize = None
                self._camwidget.show_all()
                logger.info(f"Video capture setup using {webcam}")
            self._winsize = newwinsize
            self._webcam = webcam

        elif self._winsize != newwinsize and self._sinkgtkobj:
            self._winsize = newwinsize

        if self._inputserial != inputserial or (not self._kvm and inputserial):
            self._inputserial = inputserial
            self._queue = deque()
            if self._input_future:
                self._input_future.cancel()
                self._input_future = None
            self._kvm = None  # Make sure any serial is released.
            if inputserial:
                self._kvm = rp2040kvm.RP2040KVM(inputserial)
                self._do_async(self._kvm.check())

    def _try_audio(self):
        if not self._audio_toggle.get_active():
            return
        vidname = os.path.basename(self._webcam)
        try:
            import pulsectl
        except ImportError:
            logger.info("Install python pulsectrl for audio.")
            return
        pulse = pulsectl.Pulse('basic-kvm-ctl')
        # If it USB, it might have audio on another interface
        cards = glob.glob(f"/sys/class/video4linux/{vidname}/device/../*/sound/card*")
        for card in cards:
            logger.debug(f"Found audio for {vidname}")
            path = os.path.realpath(card).replace("/sys" ,"")

            srcs = pulse.source_list()
            for src in srcs:
                if src.proplist['sysfs.path'] == path:
                    logger.debug(f"Found in PulseAudio sysfs:{path}")
                    padev = src.name
                    logger.info(f"Video has audio device {padev}")
                    s =f"pulsesrc client-name=basic-kvm device={padev} ! decodebin ! audioconvert ! audioresample ! pulsesink"
                    self._audio_pipeline = Gst.parse_launch(s)
                    self._audio_pipeline.set_state(Gst.State.PLAYING)
                    return
        logger.info(f"No audio found for {vidname}")


def on_activate(app):
    win = KVMApp(app)


if __name__ == "__main__":
    asyncio.set_event_loop_policy(GLibEventLoopPolicy())
    app = Gtk.Application()
    app.connect("activate", on_activate)
    app.run(sys.argv)
