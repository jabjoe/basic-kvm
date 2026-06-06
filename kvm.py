#! /usr/bin/env python3
import logging
import sys
import glob
import gi
import os
import serial.tools.list_ports

gi.require_version("Gtk", "3.0")
gi.require_version("Gst", "1.0")
from gi.repository import Gtk, Gdk, Gst


logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)

logger = logging.getLogger(__name__)

Gst.init(sys.argv)

linux2hid = ['000', '041', '030', '031', '032', '033', '034', '035',
'036', '037', '038', '039', '045', '046', '042', '043', '020', '026',
'008', '021', '023', '028', '024', '012', '018', '019', '047', '048',
'040', '224', '004', '022', '007', '009', '010', '011', '013', '014',
'015', '051', '052', '053', '225', '050', '029', '027', '006', '025',
'005', '017', '016', '054', '055', '056', '229', '085', '226', '044',
'057', '058', '059', '060', '061', '062', '063', '064', '065', '066',
'067', '083', '071', '095', '096', '097', '086', '092', '093', '094',
'087', '089', '090', '091', '098', '099', '000', '148', '100', '068',
'069', '135', '146', '147', '138', '136', '139', '140', '088', '228',
'084', '070', '230', '000', '074', '082', '075', '080', '079', '077',
'081', '078', '073', '216', '000', '239', '238', '237', '102', '103',
'000', '072', '000', '133', '144', '145', '137', '227', '231', '101',
'243', '121', '118', '122', '119', '124', '116', '125', '244', '123',
'117', '000', '251', '000', '248', '000', '000', '000', '000', '000',
'000', '000', '240', '000', '249', '000', '000', '000', '000', '000',
'241', '242', '000', '236', '000', '235', '232', '234', '233', '000',
'000', '000', '000', '000', '000', '250', '000', '000', '247', '245',
'246', '182', '183', '000', '000', '104', '105', '106', '107', '108',
'109', '110', '111', '112', '113', '114', '115', '000', '000', '000',
'000', '000', '000', '000', '000', '000', '000', '000', '000', '000',
'000', '000', '000', '000', '000', '000', '000', '000', '000', '000',
'000', '000', '000', '000', '000', '000', '000', '000', '000', '000',
'000', '000', '000', '000', '000', '000', '000', '000', '000', '000',
'000', '000', '000', '000', '000', '000', '000', '000', '000', '000',
'000', '000', '000', '000', '000', '000', '000', '000']


class RP2040KVM:
    def __init__(self, tty):
        self._con = serial.Serial(tty, 115200, timeout=0.1)

    def sendline(self, line):
        logger.debug(f"KVM << {line}")
        self._con.write(line.encode() + b"\r\n")

    def readline(self):
        line = self._con.readline().rstrip().decode()
        logger.debug(f"KVM >> {line}")
        return line

    def get_version(self):
        self.sendline("v")
        l1 = self.readline()
        l2 = self.readline()
        if l2 == 'OK' and l1.startswith("version:"):
            return int(l1[8:])
        logger.error(f'Command "v" failed, l1:"{l1}" l2:"{l2}"')

    def linecmd(self, cmd):
        self.sendline(cmd)
        l = self.readline()
        if l == 'OK':
            return True
        logger.error(f'Command "{cmd}" failed with : {l}')

    def send_mouse_abs(self, x, y, buttons):
        self.linecmd(f"m %u %u %u 0 0" % (buttons, x, y))

    def send_keyboard(self, modifier, keycodes):
        if len(keycodes) < 6:
            keycodes += [0] * (6 - len(keycodes))
        cmd = "k %u" % modifier
        for kc in keycodes:
            kc = kc if kc < 255 and kc >= 0 else 0
            cmd += " %s" % linux2hid[kc]
        self.linecmd(cmd)


class KVMApp:

    def __init__(self, app):

        builder = Gtk.Builder()
        assert builder.add_from_file("kvm.glade")
        self._main_window = builder.get_object("kvn_window")
        assert self._main_window
        self._main_window.set_application(app)
        self._main_window.connect("key-press-event", self._on_key_press_event)

        self._serial_liststore = Gtk.ListStore(str, object)
        self._device_liststore = Gtk.ListStore(str, object)

        self._serials_dropdown = builder.get_object("serials_dropdown")
        self._viddevs_dropdown = builder.get_object("viddevs_dropdown")

        self._serials_dropdown.set_model(self._serial_liststore)
        self._viddevs_dropdown.set_model(self._device_liststore)

        self._box = builder.get_object("box")
        self._box.connect("enter-notify-event", self._on_enter_notify_event)
        self._box.connect("leave-notify-event", self._on_leave_notify_event)
        self._box.connect("motion-notify-event", self._on_motion_notify_event)
        self._box.connect("button-press-event", self._on_button_press_event)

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

        self._serials_dropdown.connect("changed", self._on_select_serial)
        self._viddevs_dropdown.connect("changed", self._on_select_viddev)

        self._box.connect("size-allocate", self._on_size_allocate)
        self._main_window.resizable = True
        self._refresh_devices()
        self._main_window.show_all()

    def _refresh_devices(self):
        self._device_liststore.clear()
        self._serial_liststore.clear()

        serialobjs = serial.tools.list_ports.comports()
        for serialobj in serialobjs:
            t = serialobj.name
            if serialobj.product:
                t += f" ({serialobj.product})"
            self._serial_liststore.append((t, serialobj))

        done=set()
        for vid in glob.glob("/sys/class/video4linux/*"):
            name = open(f"{vid}/name").readline().rstrip()
            if name not in done:
                done.add(name)
                vid = f"/dev/{os.path.basename(vid)}"
                self._device_liststore.append((name, vid))

    def _on_select_serial(self, combobox):
        serialobj = self._serial_liststore[combobox.get_active()][1]
        self._resetup(inputserial=serialobj.device)

    def _on_select_viddev(self, combobox):
        viddev = self._device_liststore[combobox.get_active()][1]
        self._resetup(viddev=viddev)

    def _on_key_press_event(self, appwin, event):
        has_ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        has_shift = event.state & Gdk.ModifierType.SHIFT_MASK
        has_alt = event.state & Gdk.ModifierType.MOD1_MASK
        has_super = event.state & Gdk.ModifierType.SUPER_MASK

        mod = 0
        mod |= 1 if has_ctrl else 0
        mod |= 2 if has_shift else 0
        mod |= 4 if has_alt else 0
        mod |= 8 if has_super else 0

        keycodes = event.hardware_keycode

        logger.debug(f"Keyboards : keycodes:{keycodes} mod:{mod}")

        if not self._kvm:
            return

        self._kvm.send_keyboard(modifier=mod, keycodes=[keycodes])

    def _on_button_press_event(self, appwin, event):
        if event.type == Gdk.EventType.BUTTON_RELEASE:
            self._mouse_buttons ^= event.button
        else:
            self._mouse_buttons |= event.button
        logger.debug(f"Mouse buttons : {self._mouse_buttons}")

        if not self._kvm:
            return

        self._kvm.send_mouse_abs(
            x=self._mousepos[0],
            y=self._mousepos[1],
            buttons=self._mouse_buttons,
        )

    def _on_enter_notify_event(self, appwin, event):
        self._box.grab_add()

    def _on_leave_notify_event(self, appwin, event):
        self._box.grab_remove()

    def _on_motion_notify_event(self, appwin, event):

        if not self._vidsize:
            return

        if not self._camsize and not self._update_camsize():
            return

        x = int((event.x / self._vidsize[0]) * self._camsize[0])
        y = int((event.y / self._vidsize[1]) * self._camsize[1])

        logger.debug(f"Mouse {x} {y} : {self._mouse_buttons}")

        self._mousepos[0] = x
        self._mousepos[1] = y

        if not self._kvm:
            return

        self._kvm.send_mouse_abs(x=x, y=y, buttons=self._mouse_buttons)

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
                        logger.debug(f"Screen map {(w,h)} -> {vidsize}")
                        return True

    def _on_size_allocate(self, wdgt, allocation):
        vidsize = (allocation.width, allocation.height)
        self._setup(vidsize, self._webcam, self._inputserial)

    def _resetup(self, viddev=None, inputserial=None):
        cursize = (
            self._box.get_allocated_width(),
            self._box.get_allocated_height(),
        )
        viddev=viddev if viddev else self._webcam
        inputserial=inputserial if inputserial else self._inputserial
        self._setup(cursize, viddev, inputserial)

    def _setup(self, newvidsize, webcam, inputserial):
        logger.debug(f"Setup: Size:{newvidsize} Webcam:{webcam} Input:{inputserial}")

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

        if self._inputserial != inputserial or (
            not self._kvm and inputserial):
            self._inputserial = inputserial
            self._kvm = None  # Make sure any serial is released.
            self._kvm = RP2040KVM(inputserial)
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
