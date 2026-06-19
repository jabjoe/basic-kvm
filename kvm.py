#! /usr/bin/env python3
import logging
import glob
import yaml
import sys
import gi
import os
import serial.tools.list_ports

gi.require_version("Gtk", "3.0")
gi.require_version("Gst", "1.0")
from gi.repository import Gtk, Gdk, Gst

import rp2040kvm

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
        self._device_liststore = Gtk.ListStore(str, object)

        self._x_spinner = builder.get_object("x_scale_spinner")
        self._y_spinner = builder.get_object("y_scale_spinner")

        self._x_scale_adj = builder.get_object("x_scale_adj")
        self._y_scale_adj = builder.get_object("y_scale_adj")

        self._serials_dropdown = builder.get_object("serials_dropdown")
        self._viddevs_dropdown = builder.get_object("viddevs_dropdown")

        self._controls = [
            self._serials_dropdown,
            self._viddevs_dropdown,
            self._x_spinner,
            self._y_spinner,
        ]

        self._serials_dropdown.set_model(self._serial_liststore)
        self._viddevs_dropdown.set_model(self._device_liststore)

        self._box = builder.get_object("box")
        self._box.connect("enter-notify-event", self._on_enter_notify_event)
        self._box.connect("leave-notify-event", self._on_leave_notify_event)
        self._box.connect("motion-notify-event", self._on_motion_notify_event)
        self._box.connect("button-press-event", self._on_button_event)
        self._box.connect("button-release-event", self._on_button_event)

        self._webcam = None
        self._inputserial = None
        self._pipeline = None
        self._vidwidget = None
        self._mouse_buttons = 0
        self._sinkgtkobj = None
        self._srcobj = None
        self._vidsize = None
        self._camsize = None
        self._kvm = None
        self._mousepos = [0, 0]
        self._loading = False

        self._serials_dropdown.connect("changed", lambda _: self._connect())
        self._viddevs_dropdown.connect("changed", lambda _: self._connect())
        self._x_spinner.connect("value-changed", lambda _: self._save_config())
        self._y_spinner.connect("value-changed", lambda _: self._save_config())

        self._box.connect("size-allocate", self._on_size_allocate)
        self._main_window.resizable = True
        self._refresh_devices()
        self._load_config()
        self._main_window.show_all()
        self._connect()

    def _load_config(self):
        if os.path.exists("config.yaml"):
            logger.debug("Load config")
            self._loading = True
            try:
                with open("config.yaml") as f:
                    config = yaml.safe_load(f)
                    video = config.get("video")
                    if video:
                        index = self._find_index(self._device_liststore, video)
                        if index >= 0:
                            self._viddevs_dropdown.set_active(index)
                    serial = config.get("serial")
                    if serial:
                        index = self._find_index(
                            self._serial_liststore, serial
                        )
                        if index >= 0:
                            self._serials_dropdown.set_active(index)
                    x_scale = config.get("x_scale")
                    if x_scale:
                        self._x_scale_adj.set_value(x_scale)
                    y_scale = config.get("y_scale")
                    if y_scale:
                        self._y_scale_adj.set_value(y_scale)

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
        logger.debug(f"Entry {entry} not found")
        return -1

    def _save_config(self):
        return
        if self._loading:
            return
        logger.debug("Save config")
        try:
            with open("config.yaml", "w") as f:
                config = {
                    "video": self._webcam,
                    "serial": self._inputserial,
                    "x_scale": self._x_scale_adj.get_value(),
                    "y_scale": self._y_scale_adj.get_value(),
                }
                yaml.dump(config, f)
        except Exception as e:
            logger.error(f"Failed to save config : {e}")

    def _refresh_devices(self):
        self._device_liststore.clear()
        self._serial_liststore.clear()

        serialobjs = serial.tools.list_ports.comports()
        for serialobj in serialobjs:
            t = serialobj.name
            if serialobj.product:
                t += f" ({serialobj.product})"
            self._serial_liststore.append((t, serialobj.device))

        done = set()
        for vid in sorted(glob.glob("/sys/class/video4linux/*")):
            name = open(f"{vid}/name").readline().rstrip()
            if name not in done:
                done.add(name)
                vid = f"/dev/{os.path.basename(vid)}"
                logger.debug(f"video: {name} = {vid}")
                self._device_liststore.append((name, vid))

    def _connect(self):
        if self._loading:
            return
        vid_index = self._viddevs_dropdown.get_active()
        serial_index = self._serials_dropdown.get_active()
        viddev = (
            self._device_liststore[vid_index][1] if vid_index >= 0 else None
        )
        inputserial = (
            self._serial_liststore[serial_index][1]
            if serial_index >= 0
            else None
        )
        self._resetup(viddev=viddev, inputserial=inputserial)

    def _get_as_modifier(self, event):
        mod = rp2040kvm.Modifier(
            has_ctrl=event.state & Gdk.ModifierType.CONTROL_MASK,
            has_shift=event.state & Gdk.ModifierType.SHIFT_MASK,
            has_alt=event.state & Gdk.ModifierType.MOD1_MASK,
            has_super=event.state & Gdk.ModifierType.SUPER_MASK,
        )
        logger.debug(f"Keyboard modifier {mod}")
        return mod

    def _on_key_press_event(self, appwin, event):
        mod = self._get_as_modifier(event)
        keycode = event.hardware_keycode

        logger.debug(f"Keyboards Down : keycode:{keycode} mod:{mod}")

        if not self._kvm:
            return

        keycode = self._kvm.translate_keycode(keycode)
        if not keycode:
            return

        self._kvm.press_keyboard(mod, keycode)

    def _on_key_release_event(self, appwin, event):
        mod = self._get_as_modifier(event)
        keycode = event.hardware_keycode

        logger.debug(f"Keyboard Up : keycode:{keycode} mod:{mod}")

        if not self._kvm:
            return

        keycode = self._kvm.translate_keycode(keycode)
        if not keycode:
            return

        self._kvm.release_keyboard(mod, keycode)

    def _on_button_event(self, appwin, event):
        if event.type == Gdk.EventType.BUTTON_RELEASE:
            self._mouse_buttons ^= event.button
        else:
            self._mouse_buttons |= event.button
        logger.debug(f"Mouse buttons : {self._mouse_buttons}")

        if not self._kvm:
            return

        self._kvm.update_mouse_abs(
            x=self._mousepos[0],
            y=self._mousepos[1],
            buttons=self._mouse_buttons,
        )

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

        if not self._vidsize:
            return

        if not self._camsize and not self._update_camsize():
            return

        vid_aspect = self._vidsize[0] / self._vidsize[1]
        cam_aspect = self._camsize[0] / self._camsize[1]

        valid_width = self._vidsize[0]
        valid_height = self._vidsize[1]
        x_offset = 0
        y_offset = 0

        if cam_aspect > vid_aspect:
            # Borders top/bottom
            valid_height = self._vidsize[0] * (1 / cam_aspect)
            y_offset = (self._vidsize[1] - valid_height) / 2
        elif cam_aspect < vid_aspect:
            # Borders left/right
            valid_width = self._vidsize[1] * cam_aspect
            x_offset = (self._vidsize[0] - valid_width) / 2

        x = max(min(event.x - x_offset, valid_width), 0)
        y = max(min(event.y - y_offset, valid_height), 0)

        x = int(
            (x / valid_width)
            * self._camsize[0]
            * self._x_scale_adj.get_value()
        )
        y = int(
            (y / valid_height)
            * self._camsize[1]
            * self._y_scale_adj.get_value()
        )

        logger.debug(f"Mouse {x} {y} : {self._mouse_buttons}")

        self._mousepos[0] = x
        self._mousepos[1] = y

        if not self._kvm:
            return

        self._kvm.update_mouse_abs(x=x, y=y, buttons=self._mouse_buttons)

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
        vidsize = (allocation.width, allocation.height)
        self._setup(vidsize, self._webcam, self._inputserial)

    def _resetup(self, viddev=None, inputserial=None):
        cursize = (
            self._box.get_allocated_width(),
            self._box.get_allocated_height(),
        )
        viddev = viddev if viddev else self._webcam
        inputserial = inputserial if inputserial else self._inputserial
        self._setup(cursize, viddev, inputserial)

    def _setup(self, newvidsize, webcam, inputserial):
        logger.debug(
            f"Setup: Size:{newvidsize} Webcam:{webcam} Input:{inputserial}"
        )

        if newvidsize and (
            (self._webcam != webcam) or (webcam and not self._vidwidget)
        ):
            if self._vidwidget:
                self._box.remove(self._vidwidget)
                self._vidwidget = None
                self._sinkgtkobj = None

            if self._pipeline:
                self._pipeline.set_state(Gst.State.PAUSED)
                self._pipeline = None
                self._srcobj = None

            if webcam:
                s = f"v4l2src do-timestamp=true device={webcam}\
 name=pipestart ! decodebin3 name=decodesrc ! videoconvert ! gtksink name=sinkgtkobj"
                logger.debug(f"Gstreamer : {s}")
                self._pipeline = Gst.parse_launch(s)
                self._srcobj = self._pipeline.get_by_name("pipestart")
                self._sinkgtkobj = self._pipeline.get_by_name("sinkgtkobj")
                self._vidwidget = self._sinkgtkobj.props.widget
                self._box.add(self._vidwidget)
                self._box.set_above_child(True)
                self._pipeline.set_state(Gst.State.PLAYING)
                self._vidwidget.show_all()
                logger.debug(f"Video capture setup using {webcam}")
            self._vidsize = newvidsize
            self._webcam = webcam

        elif self._vidsize != newvidsize and self._sinkgtkobj:
            self._vidsize = newvidsize

        if self._inputserial != inputserial or (not self._kvm and inputserial):
            self._inputserial = inputserial
            self._kvm = None  # Make sure any serial is released.
            self._kvm = rp2040kvm.RP2040KVM(inputserial)
            if self._kvm.get_version() == 0:
                logger.debug("Serial input setup.")
            else:
                self._kvm = None
                logger.warning("Not expected KVM serial comms.")


def on_activate(app):
    win = KVMApp(app)


app = Gtk.Application()
app.connect("activate", on_activate)
app.run(sys.argv)
