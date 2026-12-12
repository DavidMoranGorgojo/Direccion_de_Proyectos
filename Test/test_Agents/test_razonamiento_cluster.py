"""Los modelos de Legio razonan antes de contestar y agotaban los 512 tokens sin responder."""
import json
import unittest
from unittest.mock import MagicMock, Mock, patch

from Agents.agente1.cliente_cluster import ClienteClusterLegio

OK = {"choices": [{"message": {"content": "hola"}, "finish_reason": "stop"}]}
MENSAJES = [{"role": "user", "content": "x"}]
AJUSTES = {"rapido": {"reasoning_effort": "low"},
           "potente": {"chat_template_kwargs": {"enable_thinking": False}}}


class AjustesDeRazonamiento(unittest.TestCase):
    @patch("Agents.agente1.cliente_cluster.OpenAI", None)
    @patch("urllib.request.urlopen")
    def test_http_nativo_envia_el_ajuste_de_cada_rol(self, urlopen):
        contexto = MagicMock()
        contexto.__enter__.return_value.read.return_value = json.dumps(OK).encode()
        urlopen.return_value = contexto
        cliente = ClienteClusterLegio(api_key="clave-de-prueba")
        for rol, ajuste in AJUSTES.items():
            with self.subTest(rol=rol):
                cliente.consultar(MENSAJES, rol=rol)
                cuerpo = json.loads(urlopen.call_args.args[0].data)
                self.assertEqual({k: cuerpo.get(k) for k in ajuste}, ajuste)

    def test_sdk_envia_el_ajuste_de_cada_rol(self):
        cliente = ClienteClusterLegio(api_key="clave-de-prueba")
        sdk = Mock()
        sdk.chat.completions.create.return_value.model_dump.return_value = OK
        cliente._sdk_client = sdk
        for rol, ajuste in AJUSTES.items():
            with self.subTest(rol=rol):
                cliente.consultar(MENSAJES, rol=rol)
                self.assertEqual(sdk.chat.completions.create.call_args.kwargs["extra_body"], ajuste)


if __name__ == "__main__":
    unittest.main()
