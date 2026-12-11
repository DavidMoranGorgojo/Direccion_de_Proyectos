"""Tokens que gasta cada consulta: el cliente del clúster suma el `usage` por modelo y el servicio lo devuelve."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from Agents import service
from Agents.agente1.cliente_cluster import ClienteClusterLegio, RespuestaTruncadaClusterError

MENSAJES = [{"role": "user", "content": "x"}]


def http(cuerpo):
    contexto = MagicMock()
    contexto.__enter__.return_value.read.return_value = json.dumps(cuerpo).encode()
    return contexto


def completion(texto="ok", entrada=None, salida=None, finish="stop"):
    cuerpo = {"choices": [{"message": {"content": texto}, "finish_reason": finish}]}
    if entrada is not None:
        cuerpo["usage"] = {"prompt_tokens": entrada, "completion_tokens": salida}
    return http(cuerpo)


@patch("Agents.agente1.cliente_cluster.OpenAI", None)
@patch("urllib.request.urlopen")
class UsoDelCliente(unittest.TestCase):
    def cliente(self):
        return ClienteClusterLegio(api_key="clave-de-prueba")

    def test_suma_por_modelo(self, urlopen):
        c = self.cliente()
        urlopen.side_effect = [completion(entrada=100, salida=10), completion(entrada=50, salida=5),
                               completion(entrada=300, salida=40)]
        c.consultar(MENSAJES, rol="rapido")
        c.consultar(MENSAJES, rol="rapido")
        c.consultar(MENSAJES, rol="potente")
        self.assertEqual(c.uso(), {"rapido": {"entrada": 150, "salida": 15},
                                   "potente": {"entrada": 300, "salida": 40}})

    def test_sin_llamadas_o_sin_usage_no_hay_dato(self, urlopen):
        c = self.cliente()
        self.assertIsNone(c.uso())
        urlopen.return_value = completion()
        c.consultar(MENSAJES, rol="rapido")
        self.assertIsNone(c.uso())              # el clúster no dijo cuánto gastó: no se inventa un cero

    def test_reiniciar_empieza_de_cero(self, urlopen):
        c = self.cliente()
        urlopen.return_value = completion(entrada=7, salida=3)
        c.consultar(MENSAJES, rol="rapido")
        c.reiniciar_uso()
        self.assertIsNone(c.uso())
        c.consultar(MENSAJES, rol="rapido")
        self.assertEqual(c.uso()["rapido"], {"entrada": 7, "salida": 3})

    def test_una_respuesta_truncada_gasta_tokens_igualmente(self, urlopen):
        c = self.cliente()
        urlopen.return_value = completion("a medias", entrada=20, salida=512, finish="length")
        with self.assertRaises(RespuestaTruncadaClusterError):
            c.consultar(MENSAJES, rol="potente")
        self.assertEqual(c.uso()["potente"], {"entrada": 20, "salida": 512})

    def test_valores_raros_en_usage_se_ignoran(self, urlopen):
        c = self.cliente()
        urlopen.return_value = completion(entrada="muchos", salida=-4)
        c.consultar(MENSAJES, rol="rapido")
        self.assertEqual(c.uso()["rapido"], {"entrada": 0, "salida": 0})


class UsoEnElServicio(unittest.TestCase):
    def consulta(self, cliente):
        agente = SimpleNamespace(cliente_cluster=cliente)
        resultado = {"trace_id": "t", "estado": "respuesta", "texto": "ok", "fuentes": [], "codigo_error": ""}
        with patch.object(service, "_crear_agente", return_value=agente), \
                patch.object(service, "consultar_asistente", side_effect=lambda *a, **k: dict(resultado)) as m:
            service.sessions.clear()
            respuesta = service.query(service.Query(conversacion_id="c-uso", pregunta="¿Cómo purgo el circuito?"))
        return respuesta, m

    def test_la_respuesta_lleva_el_uso_de_esa_consulta(self):
        cliente = MagicMock()
        cliente.uso.return_value = {"rapido": {"entrada": 5, "salida": 1}, "potente": {"entrada": 9, "salida": 2}}
        respuesta, _ = self.consulta(cliente)
        cliente.reiniciar_uso.assert_called_once()
        self.assertEqual(respuesta["uso_llm"]["potente"], {"entrada": 9, "salida": 2})

    def test_sin_clúster_o_sin_dato_no_hay_campo(self):
        self.assertNotIn("uso_llm", self.consulta(None)[0])
        sin_dato = MagicMock()
        sin_dato.uso.return_value = None
        self.assertNotIn("uso_llm", self.consulta(sin_dato)[0])


if __name__ == "__main__":
    unittest.main()
