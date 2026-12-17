from datetime import time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from agendamentos.models import Agendamento
from clinicas.models import Clinica
from pacientes.models import Paciente

Usuario = get_user_model()


class AgendamentoPublicoConcorrenciaTests(APITestCase):
    def setUp(self):
        self.clinica = Clinica.objects.create(
            nome="Dermatologia Teste",
            slug="dermato-teste",
            duracao_slot_minutos=30,
            hora_abertura=time(8, 0),
            hora_fechamento=time(12, 0),
        )
        self.horario = (timezone.now() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        primeiro = Paciente.objects.create(
            clinica=self.clinica, nome="Primeiro Paciente", cpf="11144477735"
        )
        Agendamento.objects.create(
            clinica=self.clinica, paciente=primeiro, data_hora=self.horario, status="agendado"
        )
        self.payload = {
            "nome": "Paciente Concorrente",
            "cpf": "22255588896",
            "email": "concorrente@teste.com",
            "senha": "SenhaForte123!",
            "data_hora": self.horario.isoformat(),
        }

    def _agendar(self):
        return self.client.post(
            f"/api/clinicas/{self.clinica.slug}/agendar/", data=self.payload, format="json"
        )

    def test_horario_ocupado_retorna_409(self):
        response = self._agendar()
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_corrida_no_agendamento_publico_retorna_409_sem_deixar_conta_orfa(self):
        """Simula duas requisições simultâneas: a checagem em Python não vê o
        conflito (o outro paciente gravou logo depois dela), mas o banco recusa."""
        with patch("clinicas.views.horario_ocupado", return_value=False):
            response = self._agendar()

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertFalse(Usuario.objects.filter(email="concorrente@teste.com").exists())
        self.assertFalse(Paciente.objects.filter(cpf="22255588896").exists())
        self.assertEqual(Agendamento.objects.filter(data_hora=self.horario).count(), 1)
