from main.models.colaborador_model import Colaborador


def colaboradores(request):
    return {"colaboradores": Colaborador.objects.all()}
