from rest_framework.decorators import api_view
from rest_framework.views import APIView


@api_view(["GET", "POST"])
def club_list(request):
    pass


class ClubDetail(APIView):
    def get(self, request, pk):
        pass

    def delete(self, request, pk):
        pass
