from .models import Membership


class CurrentCompanyMiddleware:
    """Attaches the signed-in person's Company and role to every request.

    Screens use request.company to filter every query, which is what keeps
    one Company's data hidden from every other Company (FR-01, Q-AUTH-01).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.company = None
        request.membership = None
        if request.user.is_authenticated:
            membership = Membership.objects.select_related("company").filter(user=request.user).first()
            if membership:
                request.membership = membership
                request.company = membership.company
        return self.get_response(request)
