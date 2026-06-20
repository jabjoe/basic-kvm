from collections import namedtuple
import sys
import serial
import logging

logging.basicConfig(stream=sys.stdout, level=logging.WARNING)

logger = logging.getLogger(__name__)

linux2hid = [  0,  41,  30,  31,  32,  33,  34,  35,
 36,  37,  38,  39,  45,  46,  42,  43,  20,  26,
  8,  21,  23,  28,  24,  12,  18,  19,  47,  48,
 40, 224,   4,  22,   7,   9,  10,  11,  13,  14,
 15,  51,  52,  53, 225,  50,  29,  27,   6,  25,
  5,  17,  16,  54,  55,  56, 229,  85, 226,  44,
 57,  58,  59,  60,  61,  62,  63,  64,  65,  66,
 67,  83,  71,  95,  96,  97,  86,  92,  93,  94,
 87,  89,  90,  91,  98,  99,   0, 148, 100,  68,
 69, 135, 146, 147, 138, 136, 139, 140,  88, 228,
 84,  70, 230,   0,  74,  82,  75,  80,  79,  77,
 81,  78,  73, 216,   0, 239, 238, 237, 102, 103,
  0,  72,   0, 133, 144, 145, 137, 227, 231, 101,
243, 121, 118, 122, 119, 124, 116, 125, 244, 123,
117,   0, 251,   0, 248,   0,   0,   0,   0,   0,
  0,   0, 240,   0, 249,   0,   0,   0,   0,   0,
241, 242,   0, 236,   0, 235, 232, 234, 233,   0,
  0,   0,   0,   0,   0, 250,   0,   0, 247, 245,
246, 182, 183,   0,   0, 104, 105, 106, 107, 108,
109, 110, 111, 112, 113, 114, 115,   0,   0,   0,
  0,   0,   0,   0,   0,   0,   0,   0,   0,   0,
  0,   0,   0,   0,   0,   0,   0,   0,   0,   0,
  0,   0,   0,   0,   0,   0,   0,   0,   0,   0,
  0,   0,   0,   0,   0,   0,   0,   0,   0,   0,
  0,   0,   0,   0,   0,   0,   0,   0,   0,   0,
  0,   0,   0,   0,   0,   0,   0,   0]


Modifier = namedtuple('Modifier', ['has_ctrl', 'has_shift',
                                   'has_alt', 'has_super'])


class RP2040KVM:
    def __init__(self, tty):
        try:
            self._con = serial.Serial(tty, 115200, timeout=0.1)
        except serial.serialutil.SerialException as e:
            logger.error(f"Failed to setup serial {tty} : {e}")
            self._con = None
        except OSError as e:
            logger.error(f"Failed to setup serial {tty} : {e}")
            self._con = None
        self._pressed = set()

    def sendline(self, line):
        logger.debug(f"KVM << {line}")
        if not self._con:
            return
        self._con.write(line.encode() + b"\r\n")

    def readline(self):
        if not self._con:
            return None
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

    def do_cmd(self, cmd):
        self.sendline(cmd)
        l = self.readline()
        if l == 'OK':
            return True
        logger.error(f'Command "{cmd}" failed with : {l}')

    def update_mouse_abs(self, x, y, buttons):
        self.do_cmd(f"m %u %u %u 0 0" % (buttons, x, y))

    def translate_keycode(self, keycode):
        keycode-=8 # There is an 8 offset between evdev and libinput keycodes
        if keycode > 255 or keycode < 0:
            return
        keycode=linux2hid[keycode]
        if not keycode:
            return
        return keycode

    def release_keyboard(self, modifier, keycode):
        if keycode not in self._pressed:
            return
        self._pressed.remove(keycode)
        self.update_keyboard(modifier)

    def press_keyboard(self, modifier, keycode):
        if len(self._pressed) >= 6:
            return
        self._pressed.add(keycode)
        self.update_keyboard(modifier)

    def update_keyboard(self, modifier):
        mod = 0
        mod |= 1 if modifier.has_ctrl else 0
        mod |= 2 if modifier.has_shift else 0
        mod |= 4 if modifier.has_alt else 0
        mod |= 8 if modifier.has_super else 0
        keycodes = [str(k) for k in self._pressed]
        if len(keycodes) < 6:
            keycodes += ['0'] * (6 - len(keycodes))
        cmd = "k %u " % mod
        cmd += " ".join(keycodes)
        self.do_cmd(cmd)
