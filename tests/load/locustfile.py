"""Carga de lectura para validar el pico estimado de 160 usuarios simultáneos.

Uso:
    locust -f tests/load/locustfile.py --headless -u 160 -r 20 -t 1m --host http://127.0.0.1:8000
"""

from locust import HttpUser, between, task


class Visitante(HttpUser):
    wait_time = between(1, 4)

    @task(5)
    def inicio(self):
        self.client.get("/")

    @task(4)
    def buscar_canchas(self):
        self.client.get("/canchas?deporte=Fútbol")

    @task(1)
    def manifiesto(self):
        self.client.get("/manifest.json")
