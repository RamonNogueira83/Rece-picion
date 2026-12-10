from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from agendamentos.models import Agendamento
from clinicas.models import Clinica
from pacientes.models import Paciente

Usuario = get_user_model()


class HorarioUnicoAgendamentoTests(APITestCase):
    """A regra "um agendamento ativo por horário em cada clínica" é garantida
    pelo banco (UniqueConstraint), não só pela checagem em Python."""

    def setUp(self):
        self.clinica = Clinica.objects.create(
            nome="Clínica Horário Único", slug="horario-unico", duracao_slot_minutos=20
        )
        self.recepcao = Usuario.objects.create_user(
            username="recep_horario",
            password="password123",
            role="recepcao",
            clinica=self.clinica,
        )
        self.paciente_1 = Paciente.objects.create(
            clinica=self.clinica, nome="Paciente Um", cpf="11144477735"
        )
        self.paciente_2 = Paciente.objects.create(
            clinica=self.clinica, nome="Paciente Dois", cpf="22255588896"
        )
        self.horario = (timezone.now() + timedelta(days=1)).replace(
            hour=9, minute=0, second=0, microsecond=0
        )

    def _criar(self, paciente, status_agendamento="agendado"):
        return Agendamento.objects.create(
            clinica=self.clinica,
            paciente=paciente,
            data_hora=self.horario,
            status=status_agendamento,
        )

    def test_banco_recusa_dois_agendamentos_ativos_no_mesmo_horario(self):
        self._criar(self.paciente_1)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._criar(self.paciente_2)

    def test_agendamento_cancelado_nao_bloqueia_o_horario(self):
        self._criar(self.paciente_1, status_agendamento="cancelado")
        novo = self._criar(self.paciente_2)
        self.assertEqual(novo.status, "agendado")

    def test_recepcao_recebe_409_ao_agendar_horario_ocupado(self):
        self._criar(self.paciente_1)
        self.client.force_authenticate(user=self.recepcao)
        response = self.client.post(
            "/api/agendamentos/",
            {"paciente": self.paciente_2.id, "data_hora": self.horario.isoformat()},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(
            Agendamento.objects.filter(clinica=self.clinica).exclude(status="cancelado").count(), 1
        )

    def test_reativar_cancelado_em_horario_ocupado_retorna_409(self):
        cancelado = self._criar(self.paciente_1, status_agendamento="cancelado")
        self._criar(self.paciente_2)
        self.client.force_authenticate(user=self.recepcao)
        response = self.client.patch(
            f"/api/agendamentos/{cancelado.id}/status/",
            {"status": "agendado"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        cancelado.refresh_from_db()
        self.assertEqual(cancelado.status, "cancelado")
