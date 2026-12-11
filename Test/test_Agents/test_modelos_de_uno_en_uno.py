"""Cargar o usar BGE-M3 y el reranker desde dos hilos a la vez mataba el proceso de agentes."""
import threading
import time
import unittest
from unittest.mock import patch

from Agents import service


class ModelosDeUnoEnUno(unittest.TestCase):
    def test_consultas_y_comprobacion_de_salud_no_se_solapan(self):
        dentro, maximo, candado = [0], [0], threading.Lock()

        def usar_modelos(*args, **kwargs):
            with candado:
                dentro[0] += 1
                maximo[0] = max(maximo[0], dentro[0])
            time.sleep(0.05)
            with candado:
                dentro[0] -= 1
            return {"estado": "sin_evidencia", "evidencias": [], "status": "ok"}

        query = {"texto_busqueda": "bomba", "opciones": {},
                 "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []}}
        with patch.object(service, "recuperar_evidencias", usar_modelos), \
                patch.object(service, "check_readiness", usar_modelos), \
                patch.object(service, "_modelos_a2_verificados", False):
            hilos = [threading.Thread(target=service.consultar_agente2_real, args=(query,)) for _ in range(3)]
            hilos.append(threading.Thread(target=service._salud_agente2))
            for h in hilos:
                h.start()
            for h in hilos:
                h.join()
        self.assertEqual(maximo[0], 1)


if __name__ == "__main__":
    unittest.main()
