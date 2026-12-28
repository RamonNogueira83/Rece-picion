from datetime import datetime
from django.db import IntegrityError, transaction
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.response import Response

from .models import Agendamento
from .serializers import AgendamentoSerializer


class HorarioOcupado(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Já existe um agendamento ativo nesta clínica neste horário."
    default_code = "horario_ocupado"


def _existe_conflito(clinica, data_hora, ignorar_id=None):
    conflitos = Agendamento.objects.filter(clinica=clinica, data_hora=data_hora).exclude(
        status="cancelado"
    )
    if ignorar_id is not None:
        conflitos = conflitos.exclude(pk=ignorar_id)
    return conflitos.exists()


def salvar_sem_conflito(salvar, clinica, data_hora, ignorar_id=None):
    """Executa `salvar()` e converte a violação da UniqueConstraint de horário
    em HTTP 409. Outros erros de integridade continuam subindo normalmente."""
    try:
        with transaction.atomic():
            return salvar()
    except IntegrityError:
        if _existe_conflito(clinica, data_hora, ignorar_id):
            raise HorarioOcupado()
        raise


class AgendamentoViewSet(viewsets.ModelViewSet):
    queryset = Agendamento.objects.all()
    serializer_class = AgendamentoSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        queryset = Agendamento.objects.select_related("paciente", "clinica").all()

        # Se for paciente, vê apenas os agendamentos dele
        if getattr(user, "role", "") == "paciente":
            return queryset.filter(paciente__usuario=user).order_by("-data_hora")

        # Se tiver clínica associada (médico / recepcionista)
        if getattr(user, "role", "") != "admin" and getattr(user, "clinica", None):
            queryset = queryset.filter(clinica=user.clinica)
        elif "clinica" in self.request.query_params:
            clinica_slug = self.request.query_params.get("clinica")
            if clinica_slug:
                queryset = queryset.filter(clinica__slug=clinica_slug)

        # Filtro opcional por data (AAAA-MM-DD)
        data_filtro = self.request.query_params.get("data")
        if data_filtro:
            try:
                data_obj = datetime.strptime(data_filtro, "%Y-%m-%d").date()
                queryset = queryset.filter(data_hora__date=data_obj)
            except ValueError:
                pass

        # Filtro opcional por status
        status_filtro = self.request.query_params.get("status")
        if status_filtro:
            queryset = queryset.filter(status=status_filtro)

        return queryset.order_by("data_hora")

    def _salvar(self, serializer, **kwargs):
        instancia = serializer.instance
        dados = {**serializer.validated_data, **kwargs}
        clinica = dados.get("clinica", getattr(instancia, "clinica", None))
        data_hora = dados.get("data_hora", getattr(instancia, "data_hora", None))
        salvar_sem_conflito(
            lambda: serializer.save(**kwargs),
            clinica,
            data_hora,
            ignorar_id=instancia.pk if instancia else None,
        )

    def perform_create(self, serializer):
        user = self.request.user
        if getattr(user, "clinica", None) and not serializer.validated_data.get("clinica"):
            self._salvar(serializer, clinica=user.clinica)
        else:
            self._salvar(serializer)

    def perform_update(self, serializer):
        self._salvar(serializer)

    @action(detail=False, methods=["get"], url_path="meus")
    def meus(self, request):
        """Retorna os agendamentos do paciente logado"""
        user = request.user
        agendamentos = Agendamento.objects.filter(
            paciente__usuario=user
        ).select_related("clinica", "paciente").order_by("-data_hora")
        serializer = self.get_serializer(agendamentos, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=["post"], url_path="cancelar")
    def cancelar(self, request, pk=None):
        agendamento = self.get_object()
        user = request.user

        # Paciente só pode cancelar se for o agendamento dele
        if getattr(user, "role", "") == "paciente":
            if agendamento.paciente.usuario != user:
                return Response(
                    {"erro": "Permissão negada."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        agendamento.status = "cancelado"
        agendamento.save()
        return Response(
            {
                "mensagem": "Agendamento cancelado com sucesso.",
                "agendamento": self.get_serializer(agendamento).data,
            }
        )

    @action(detail=True, methods=["patch"], url_path="status")
    def atualizar_status(self, request, pk=None):
        agendamento = self.get_object()
        novo_status = request.data.get("status")
        status_validos = [s[0] for s in Agendamento.STATUS_CHOICES]

        if novo_status not in status_validos:
            return Response(
                {"erro": f"Status inválido. Escolha entre: {', '.join(status_validos)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        agendamento.status = novo_status
        salvar_sem_conflito(
            agendamento.save,
            agendamento.clinica,
            agendamento.data_hora,
            ignorar_id=agendamento.pk,
        )
        return Response(self.get_serializer(agendamento).data)
