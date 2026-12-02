from machine import I2S, Pin
import struct, time

mic = I2S(0, sck=Pin(32), ws=Pin(33), sd=Pin(34),
          mode=I2S.RX, bits=32, format=I2S.STEREO,
          rate=16000, ibuf=8192)
buf = bytearray(1024)          # 128 pares izquierda/derecha

for _ in range(5):
    mic.readinto(buf)
    vals = struct.unpack("<256i", buf)
    izq = [vals[i] >> 8 for i in range(0, 256, 2)]
    der = [vals[i] >> 8 for i in range(1, 256, 2)]
    for nombre, c in (("IZQ", izq), ("DER", der)):
        m = sum(c) / len(c)
        rms = (sum((x - m) ** 2 for x in c) / len(c)) ** 0.5
        print(nombre, "media=%d rms=%d min=%d max=%d" % (m, rms, min(c), max(c)))
    print("---")
    time.sleep(1)
mic.deinit()