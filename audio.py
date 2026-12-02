# audio.py - Captura I2S del INMP441 y cálculo de indicadores acústicos.
# El audio se procesa en memoria y se descarta: nunca se guarda ni se envía.

import math
import micropython
from machine import I2S, Pin
import config

BLOQUE_BYTES = 4096          # 512 tramas estéreo (izq + der) de 32 bits


@micropython.native
def _analizar(buf, n, media_prev):
    """Recorre el bloque y devuelve (suma, suma_cuadrados, cruces).
    Se lee en estéreo y solo se usa el canal izquierdo (L/R del INMP441 a GND):
    cada trama ocupa 8 bytes y la muestra izquierda son los primeros 4.
    El INMP441 entrega 24 bits alineados a la izquierda en palabras de 32 bits:
    se toman los 3 bytes altos y se reducen a 16 bits."""
    suma = 0
    suma2 = 0
    cruces = 0
    signo_prev = 0
    for i in range(0, n, 8):
        v = buf[i + 1] | (buf[i + 2] << 8) | (buf[i + 3] << 16)
        if v & 0x800000:
            v -= 0x1000000
        v >>= 8                      # escala de 16 bits
        suma += v
        c = v - media_prev           # filtro básico: quita la componente DC
        suma2 += c * c
        s = 1 if c >= 0 else -1
        if signo_prev != 0 and s != signo_prev:
            cruces += 1
        signo_prev = s
    return suma, suma2, cruces


class Microfono:
    def __init__(self):
        self.i2s = I2S(0,
                       sck=Pin(config.PIN_MIC_SCK),
                       ws=Pin(config.PIN_MIC_WS),
                       sd=Pin(config.PIN_MIC_SD),
                       mode=I2S.RX, bits=32, format=I2S.STEREO,
                       rate=config.FREC_MUESTREO, ibuf=8192)
        self.buf = bytearray(BLOQUE_BYTES)
        self.media = 0.0
        self.muestras_ventana = int(config.FREC_MUESTREO * config.VENTANA_S)
        self._reiniciar()
        # Las primeras lecturas tras iniciar el I2S traen basura: se descartan
        for _ in range(4):
            self.i2s.readinto(self.buf)
        # el filtro de DC arranca con la media real (si no, la 1.a ventana sale alta)
        n = self.i2s.readinto(self.buf)
        if n > 0:
            suma, _, _ = _analizar(self.buf, n, 0)
            self.media = suma / (n // 8)

    def _reiniciar(self):
        self.acum_n = 0
        self.acum_suma2 = 0
        self.acum_cruces = 0
        self.max_db_bloque = 0.0

    @staticmethod
    def _a_db(rms):
        # dBFS -> nivel aproximado (INMP441: -26 dBFS a 94 dB SPL)
        if rms < 1:
            rms = 1
        return 20 * math.log10(rms / 32768) + 120 + config.CALIBRACION_DB

    def leer_ventana(self):
        """Lee bloques hasta completar una ventana. Devuelve un dict con
        db (RMS de la ventana), db_max (bloque más fuerte), zcr y voz."""
        while self.acum_n < self.muestras_ventana:
            n = self.i2s.readinto(self.buf)
            if n <= 0:
                continue
            muestras = n // 8
            suma, suma2, cruces = _analizar(self.buf, n, int(self.media))
            self.media = 0.9 * self.media + 0.1 * (suma / muestras)
            db_bloque = self._a_db(math.sqrt(suma2 / muestras))
            if db_bloque > self.max_db_bloque:
                self.max_db_bloque = db_bloque
            self.acum_n += muestras
            self.acum_suma2 += suma2
            self.acum_cruces += cruces

        rms = math.sqrt(self.acum_suma2 / self.acum_n)
        zcr = self.acum_cruces / self.acum_n
        db = self._a_db(rms)
        voz = (db >= config.VOZ_DB_MIN and
               config.VOZ_ZCR_MIN <= zcr <= config.VOZ_ZCR_MAX)
        r = {"db": db, "db_max": self.max_db_bloque, "zcr": zcr, "voz": voz}
        self._reiniciar()
        return r
