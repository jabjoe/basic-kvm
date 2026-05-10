#! /usr/bin/env python3
import logging
import sys
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gst', '1.0')
from gi.repository import Gtk, Gdk, Gst

from pych9329 import CH9329, SerialTransport

logging.basicConfig(stream=sys.stdout, level=logging.INFO)

logger = logging.getLogger(__name__)

Gst.init(sys.argv)

class AppWindow(Gtk.ApplicationWindow):

    def __init__(self, app):
        super(AppWindow, self).__init__(application=app)

        self.set_title('KVM')
        self.set_default_size(800, 600)
        self._box = Gtk.Box()
        self.add(self._box)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK)

        self._webcam = None
        self._inputserial = None
        self._pipeline = None
        self._vidwidget = None 
        self._mouse_buttons = 0
        self._sinkgtkobj = None
        self._srcobj = None
        self._vidsize = None
        self._camsize = None

        self.connect('show', self._on_show)
        self.connect('key-release-event', self._on_key_release_event)
        self.connect('motion-notify-event', self._on_motion_notify_event)
        self.connect('button-press-event', self._on_button_press_event)
        self.resizable = True

    def _on_key_release_event(self, appwin, event):
        if not self._ch9329:
            return

        has_ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        has_shift = event.state & Gdk.ModifierType.SHIFT_MASK
        has_alt = event.state & Gdk.ModifierType.MOD1_MASK
        has_super = event.state & Gdk.ModifierType.SUPER_MASK

        mod = 0
        mod |= 1 if has_ctrl else 0
        mod |= 2 if has_shift else 0
        mod |= 4 if has_alt else 0
        mod |= 8 if has_super else 0

        self._ch9329.send_keyboard(modifier=mod,
                                   keycodes=[event.hardware_keycode])

    def _on_button_press_event(self, appwin, event):
        if event.type == Gdk.EventType.BUTTON_RELEASE:
            self._mouse_buttons ^= event.button 
        else:
            self._mouse_buttons |= event.button 


    def _on_motion_notify_event(self, appwin, event):
        if not self._ch9329:
            return

        x = (event.x / self._vidsize[0]) * self._camsize[0]
        y = (event.y / self._vidsize[1]) * self._camsize[1]

        self._ch9329.send_mouse_abs(x=int(x),
                                    y=int(y),
                                    buttons = self._mouse_buttons)

    def _on_show(self, userdata):
        self._setup((800,600), "/dev/video0", "/dev/ttyUSB0")

    def _on_size_allocate(self, wdgt, allocation):
        vidsize = (allocation.width, allocation.height)
        self._setup(vidsize, self._webcam, self._inputserial)
        if self._srcobj:
            caps = self._srcobj.pads[0].get_current_caps()
            for n in range(caps.get_size()):
                s = caps.get_structure(n)
                w = s.get_int("width")
                h = s.get_int("height")
                if w[0] and h[0]:
                    w = w[1]
                    h = h[1]
                    self._camsize = (w, h)
                    logger.info(f"Screen map {(w,h)} -> {vidsize}")

    def _setup(self, newvidsize, webcam, inputserial):
        logger.info(f"Size:{newvidsize} Webcam:{webcam} SerialInput:{inputserial}")

        if self._webcam != webcam:
            self._webcam = webcam
            if self._vidwidget:
                self._box.remove(self._vidwidget)

            if self._pipeline:
                self._pipeline.set_state(Gst.State.PAUSED)

            s= f'v4l2src do-timestamp=true device={self._webcam} name=pipestart \
! decodebin3 name=decodesrc ! videoconvert ! videoscale ! video/x-raw,width={newvidsize[0]},height={newvidsize[1]} ! gtksink name=sinkgtkobj'
            self._pipeline = Gst.parse_launch(s)
            self._srcobj = self._pipeline.get_by_name("pipestart")
            self._sinkgtkobj = self._pipeline.get_by_name("sinkgtkobj")
            self._vidwidget = self._sinkgtkobj.props.widget
            self._vidwidget.connect('size-allocate', self._on_size_allocate)
            self._box.pack_start(self._vidwidget, True, True, 0)
            self._pipeline.set_state(Gst.State.PLAYING)
            self._vidwidget.show_all()
            self._vidsize = newvidsize

        elif self._vidsize != newvidsize:
            caps = self._sinkgtkobj.pads[0].get_current_caps()
            for n in range(caps.get_size()):
                s = caps.get_structure(n)
                s.set_value("width", newvidsize[0]);
                s.set_value("height", newvidsize[1]);
            self._vidsize = newvidsize

        if self._inputserial != inputserial:
            self._inputserial = inputserial
            self._ch9329 = None # Make sure serial is released if previous open.
            transport = SerialTransport(port=self._inputserial, baudrate=115200)
            self._ch9329 = CH9329(transport)



def on_activate(app):
    win = AppWindow(app)
    win.show_all()


app = Gtk.Application(application_id='com.zetcode.Simple')
app.connect('activate', on_activate)
app.run(sys.argv)

