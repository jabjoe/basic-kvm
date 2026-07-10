from serial_asyncio import open_serial_connection
from collections import namedtuple
import logging
import asyncio
import struct
import sys
import os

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

BINKEYBOARD = 1
BINMOUSE = 2


Modifier = namedtuple('Modifier', ['has_ctrl', 'has_shift',
                                   'has_alt', 'has_super'])


class RP2040KVM:
    def __init__(self, tty):
        self._tty = tty
        self._con = None
        self._pressed = set()
        self._version = 0

    async def get_con(self):
        if not self._con and self._tty:
            logger.info(f"Openning {self._tty}")
            try:
                self._con = await open_serial_connection(url=self._tty, baudrate=115200)
            except OSError as e:
                logger.warning(f"Failed to open {self._tty}")
                self._tty = None
        return self._con

    async def check(self):
        v = await self.get_version()
        if v is None or v > 1:
            logger.error(f"Invaid serial response for {self._tty}")
            self._con = None
            self._tty = None
        else:
            self._version = v

    async def sendline(self, line):
        con = await self.get_con()
        if not con:
            return
        reader, writer = con
        writer.write(line.encode() + b"\r\n")
        logger.debug(f"KVM << {line}")

    async def readline(self):
        con = await self.get_con()
        if not con:
            return
        reader, writer = con
        try:
            async with asyncio.timeout(0.5):
                line = await reader.readline()
                line = line.rstrip().decode()
                logger.debug(f"KVM >> {line}")
                return line
        except asyncio.TimeoutError:
            logger.warning(f"KVM timeout")
            return ""

    async def get_version(self):
        await self.sendline("v")
        l1 = await self.readline()
        l2 = await self.readline()
        if l2 == 'OK' and l1.startswith("version:"):
            return int(l1[8:])
        logger.error(f'Command "v" failed, l1:"{l1}" l2:"{l2}"')

    async def do_cmd(self, cmd):
        await self.sendline(cmd)
        l = await self.readline()
        if l == 'OK':
            return True
        logger.error(f'Command "{cmd}" failed with : {l}')

    async def do_bin(self, data):
        con = await self.get_con()
        if not con:
            return
        reader, writer = con
        data = b'b' + data
        writer.write(data)
        logger.debug(f"KVM << {data}")
        l = await self.readline()
        if l == 'OK':
            return True
        logger.error(f'Binary Command failed with : {l}')

    async def update_mouse_abs(self, x, y, buttons):
        if self._version == 0:
            await self.do_cmd(f"m %u %u %u 0 0" % (buttons, x, y))
        else:
            await self.do_bin(struct.pack("<BBHHBB", BINMOUSE, buttons, x, y, 0, 0))

    def translate_keycode(self, keycode):
        keycode-=8 # There is an 8 offset between evdev and libinput keycodes
        if keycode > 255 or keycode < 0:
            return
        keycode=linux2hid[keycode]
        if not keycode:
            return
        return keycode

    async def release_keyboard(self, modifier, keycode):
        if keycode not in self._pressed:
            return
        self._pressed.remove(keycode)
        await self.update_keyboard(modifier)

    async def press_keyboard(self, modifier, keycode):
        if len(self._pressed) >= 6:
            return
        self._pressed.add(keycode)
        await self.update_keyboard(modifier)

    async def update_keyboard(self, modifier):
        mod = 0
        mod |= 1 if modifier.has_ctrl else 0
        mod |= 2 if modifier.has_shift else 0
        mod |= 4 if modifier.has_alt else 0
        mod |= 8 if modifier.has_super else 0
        keycodes = list(self._pressed)
        if len(keycodes) < 6:
            keycodes += [0] * (6 - len(keycodes))

        if self._version == 0:
            cmd = "k %u " % mod
            cmd += " ".join([str(k) for k in keycodes])
            await self.do_cmd(cmd)
        else:
            await self.do_bin(struct.pack("<BBBBBBBB", BINKEYBOARD, mod, *keycodes))


class FakeSerial:
    def __init__(self):
        self.master_fd, self._slave_fd = os.openpty()

        self.slave_path = os.ttyname(self._slave_fd)

        print("Master:", os.ttyname(self.master_fd))
        print("Slave:", self.slave_path)

        self._reader = os.fdopen(self.master_fd, "rb")
        self.version = 0

    def test_data_process(self):
        c = self._reader.read(1)
        if c == b'b':
            packet = c + self._reader.read(8)
            line = b''
            print("PACKET", packet)
        else:
            packet = b''
            line = c + self._reader.readline().strip()
            print("LINE", line)
        if line == b'v':
            os.write(self.master_fd, b"version: %u\r\n" % self.version)
        os.write(self.master_fd, b"OK\r\n")


async def test():
    test = FakeSerial()
    kvm = RP2040KVM(test.slave_path)

    loop = asyncio.get_running_loop()
    loop.add_reader(test.master_fd, test.test_data_process)

    await kvm.check()
    await kvm.update_mouse_abs(200,200,0)
    await kvm.press_keyboard(Modifier(False,False,False,False),30)
    await kvm.release_keyboard(Modifier(False,False,False,False),30)
    test.version = 1
    await kvm.check()
    await kvm.update_mouse_abs(200,200,0)
    await kvm.press_keyboard(Modifier(False,False,False,False),30)
    await kvm.release_keyboard(Modifier(False,False,False,False),30)

if __name__ == "__main__":
    logger.setLevel(logging.DEBUG)
    asyncio.run(test())
