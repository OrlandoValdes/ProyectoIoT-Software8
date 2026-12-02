# alarmas.py - Gestión inteligente de alarmas (misma lógica que la simulación).

import config

NIVELES = ["normal", "aviso", "alerta", "critico"]


class GestorAlarmas:
    def __init__(self):
        self.modo = config.MODO_INICIAL
        # copia editable por comandos remotos
        self.umbrales = {m: dict(u) for m, u in config.MODOS.items()}
        self.histeresis = config.HISTERESIS_DB
        self.sostenido = config.SOSTENIDO_S
        self.enfriamiento = config.ENFRIAMIENTO_S
        self.escalar = config.ESCALAR_S
        self.armado = True
        self.nivel = 0
        self.confirmada = False
        self.t_activa = 0
        self.t_ultima = -self.enfriamiento
        self.t_sobre = None
        self.t_prev = None          # tiempo de la ventana anterior
        self.candidato = 0
        self.escalada = False       # crítico por falta de confirmación

    # ---------- consultas ----------
    def nombre_nivel(self):
        return NIVELES[self.nivel]

    def debe_sonar(self):
        return self.armado and self.nivel >= 2 and not self.confirmada

    # ---------- lógica ----------
    def _objetivo(self, db):
        u = self.umbrales[self.modo]
        obj = 0
        for i, n in enumerate(NIVELES[1:], 1):
            lim = u[n] - (self.histeresis if self.nivel >= i else 0)
            if db >= lim:
                obj = i
        return obj

    def actualizar(self, db, ahora):
        """Recibe el nivel promedio y el tiempo actual (s).
        Devuelve el nombre del evento ('alarma', 'escalada', 'normalizado') o None."""
        if not self.armado:
            self.nivel, self.t_sobre = 0, None
            return None
        evento = None
        # si el ciclo estuvo bloqueado (p. ej. conectando Wi-Fi), no hubo medición
        # continua: el tiempo sostenido vuelve a empezar
        if self.t_prev is not None and ahora - self.t_prev > 1.5:
            self.t_sobre = None
        self.t_prev = ahora
        obj = self._objetivo(db)
        if obj > self.nivel:
            if self.t_sobre is None or obj != self.candidato:
                self.t_sobre, self.candidato = ahora, obj
            elif (ahora - self.t_sobre >= self.sostenido and
                  ahora - self.t_ultima >= self.enfriamiento):
                self.nivel, self.confirmada = obj, False
                self.t_activa = self.t_ultima = ahora
                self.t_sobre = None
                self.escalada = False
                evento = "alarma"
        else:
            self.t_sobre = None
            # un crítico escalado se mantiene hasta confirmarse o volver a normal
            if obj < self.nivel and (not self.escalada or self.confirmada or obj == 0):
                self.nivel = obj
                self.escalada = False
                if obj == 0:
                    self.confirmada = False
                    evento = "normalizado"
        if (0 < self.nivel < 3 and not self.confirmada and
                ahora - self.t_activa >= self.escalar):
            self.nivel, self.t_activa = 3, ahora
            self.escalada = True
            evento = "escalada"
        return evento

    def confirmar(self):
        if self.nivel > 0 and not self.confirmada:
            self.confirmada = True
            return True
        return False

    # ---------- configuración remota ----------
    def aplicar(self, p):
        """Aplica los 'parametros' de un comando del dashboard."""
        if "modo_operacion" in p and p["modo_operacion"] in self.umbrales:
            self.modo = p["modo_operacion"]
        if "umbrales_db" in p:
            u = self.umbrales[self.modo]
            for k in ("aviso", "alerta", "critico"):
                if k in p["umbrales_db"]:
                    u[k] = float(p["umbrales_db"][k])
        if "sistema_armado" in p:
            self.armado = bool(p["sistema_armado"])
        if "histeresis_db" in p:
            self.histeresis = float(p["histeresis_db"])
        if "tiempo_sostenido_seg" in p:
            self.sostenido = float(p["tiempo_sostenido_seg"])
        if "tiempo_enfriamiento_seg" in p:
            self.enfriamiento = float(p["tiempo_enfriamiento_seg"])
        if p.get("confirmar_alarma"):
            self.confirmar()
